"""Contrato del proveedor AIS de solo lectura con HTTP simulado (sin red)."""

from __future__ import annotations

import base64
import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.banking.enable_banking import EnableBankingProvider, build_jwt
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    BankAccount,
    BankTransaction,
    ImportBatch,
    SyncHistory,
    Wallet,
)


class FakeResponse:
    def __init__(self, payload: dict[str, Any], status: int = 200) -> None:
        self._payload = payload
        self.status_code = status
        self.ok = 200 <= status < 300
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeHttp:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, Any] | None]] = []
        self.handlers: dict[tuple[str, str], Any] = {}

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> FakeResponse:
        path = url.split("api.enablebanking.com", 1)[-1]
        self.calls.append((method, path, json, params))
        handler = self.handlers.get((method, path))
        if handler is None:
            return FakeResponse({"message": "not found"}, 404)
        return handler(json, params) if callable(handler) else FakeResponse(handler)


@pytest.fixture()
def rsa_key(tmp_path, settings: Settings) -> tuple[Settings, RSA.RsaKey]:
    key = RSA.generate(2048)
    key_path = tmp_path / "app-private.key"
    key_path.write_bytes(key.export_key("PEM"))
    key_path.chmod(0o600)
    cfg = settings.model_copy(
        update={
            "enable_banking_app_id": "app-1234",
            "enable_banking_private_key_path": key_path,
        }
    )
    return cfg, key


def _http_with_session() -> FakeHttp:
    http = FakeHttp()
    tx_page_1 = {
        "transactions": [
            {
                "entry_reference": "ref-1",
                "booking_date": "2026-06-10",
                "value_date": "2026-06-10",
                "transaction_amount": {"currency": "EUR", "amount": "1500.50"},
                "credit_debit_indicator": "CRDT",
                "status": "BOOK",
                "debtor": {"name": "Ana"},
                "remittance_information": ["Pago P2P"],
            }
        ],
        "continuation_key": "page2",
    }
    tx_page_2 = {
        "transactions": [
            {
                "entry_reference": "ref-2",
                "booking_date": "2026-06-11",
                "value_date": "2026-06-11",
                "transaction_amount": {"currency": "EUR", "amount": "200.25"},
                "credit_debit_indicator": "DEBT",
                "status": "BOOK",
                "creditor": {"name": "Carlos"},
                "remittance_information": [],
            }
        ],
        "continuation_key": None,
    }
    http.handlers = {
        ("GET", "/application"): {"name": "test-app"},
        ("POST", "/auth"): {
            "url": "https://auth.enablebanking.com/ais/start?sessionid=1",
            "authorization_id": "1",
        },
        ("POST", "/sessions"): {
            "session_id": "sess-1",
            "accounts": [{"uid": "acc-1", "identification_hash": "hash-acc-1"}],
        },
        ("GET", "/sessions/sess-1"): {
            "session_id": "sess-1",
            "accounts": ["acc-1"],
            "accounts_data": [
                {
                    "uid": "acc-1",
                    "identification_hash": "hash-acc-1",
                    "name": "Revolut EUR",
                    "currency": "EUR",
                    "account_id": {"iban": "ES9121000418450200051332"},
                }
            ],
        },
        ("GET", "/accounts/acc-1/balances"): {
            "balances": [
                {"balance_type": "CLBD", "balance_amount": {"currency": "EUR", "amount": "1300.25"}}
            ]
        },
        ("GET", "/accounts/acc-1/transactions"): lambda _body, params: (
            FakeResponse(tx_page_1)
            if not params or "continuation_key" not in params
            else FakeResponse(tx_page_2)
        ),
        ("DELETE", "/sessions/sess-1"): {"message": "OK"},
    }
    return http


def test_jwt_rs256_verificable(rsa_key: tuple[Settings, RSA.RsaKey]) -> None:
    cfg, key = rsa_key
    token = build_jwt(cfg.enable_banking_app_id, key.export_key("PEM"), now=1_700_000_000)
    header_b64, payload_b64, sig_b64 = token.split(".")
    header = json.loads(base64.urlsafe_b64decode(header_b64 + "=="))
    payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=="))
    assert header == {"typ": "JWT", "alg": "RS256", "kid": "app-1234"}
    assert payload["iss"] == "enablebanking.com"
    assert payload["aud"] == "api.enablebanking.com"
    signature = base64.urlsafe_b64decode(sig_b64 + "==")
    pkcs1_15.new(key.publickey()).verify(
        SHA256.new(f"{header_b64}.{payload_b64}".encode("ascii")), signature
    )


def test_flujo_autorizacion_cuentas_saldos_y_desconexion(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    assert provider.get_connection_status() == {
        "provider": "enable_banking",
        "configured": True,
        "has_session": False,
        "aspsp": "Revolut (ES)",
        "mode": "read_only_ais",
    }

    provider.connect()
    auth = provider.start_authorization()
    assert "url" in auth
    auth_call = next(c for c in http.calls if c[0:2] == ("POST", "/auth"))
    body = auth_call[2] or {}
    assert body["aspsp"] == {"name": "Revolut", "country": "ES"}
    assert body["psu_type"] == "personal"
    assert body["access"]["balances"] is True and body["access"]["transactions"] is True

    provider.complete_authorization("code-from-callback")
    accounts = provider.get_accounts()
    assert len(accounts) == 1
    assert accounts[0]["iban_last4"] == "1332"
    assert "ES9121000418450200051332" not in json.dumps(accounts)
    assert session.scalars(select(BankAccount)).first() is not None

    balances = provider.get_balances()
    assert balances[0]["amount"] == Decimal("1300.25")
    assert isinstance(balances[0]["amount"], Decimal)

    txs = provider.get_transactions(account_uid="acc-1")
    assert [tx["amount_eur"] for tx in txs] == [Decimal("1500.50"), Decimal("200.25")]
    assert [tx["direction"] for tx in txs] == ["incoming", "outgoing"]
    assert txs[0]["counterparty_name"] == "Ana"
    assert txs[1]["counterparty_name"] == "Carlos"

    provider.disconnect()
    assert ("DELETE", "/sessions/sess-1", None, None) in http.calls
    assert provider.get_connection_status()["has_session"] is False


def test_sync_transactions_idempotente_y_auditable(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")

    first = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert first["inserted"] == 2
    assert first["duplicates"] == 0
    second = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert second["inserted"] == 0
    assert second["duplicates"] == 2

    rows = session.scalars(select(BankTransaction)).all()
    assert len(rows) == 2
    assert sum((r.amount_eur for r in rows if r.direction == "incoming"), Decimal(0)) == Decimal(
        "1500.50"
    )
    assert session.scalars(select(ImportBatch)).first() is not None
    assert len(session.scalars(select(SyncHistory)).all()) >= 2
    assert len(session.scalars(select(AuditLog)).all()) >= 2


def test_seed_default_wallets_idempotente(session: Session) -> None:
    """Una cartera activa por dirección, con sus dos redes y el USDC de cada una; repetir no añade."""
    from crypto_manager.blockchain.wallets import seed_default_wallets

    first = seed_default_wallets(session)
    second = seed_default_wallets(session)
    assert len(first) == len(second) == 2
    assert {w.address for w in second} == {
        "0x99786fb0c8a42562f339a0675db82edd3415ab56",
        "0x3efbd6a1dabeb972920119b8411492d8bee765fe",
    }
    for wallet in second:
        assert wallet.display_address.startswith("0x")
        assert wallet.is_active is True
        assert wallet.alias in {"Cartera 1", "Cartera 2"}
        assert {n.chain_id for n in wallet.networks} == {8453, 137}
        assert len(wallet.tokens) == 2
    assert len(session.scalars(select(Wallet)).all()) == 2


def test_seed_wallets_usa_direcciones_de_settings(
    tmp_path, settings: Settings, session: Session
) -> None:
    """La siembra toma las direcciones y las redes de la configuración, no las de los tests."""
    from crypto_manager.blockchain.wallets import seed_default_wallets

    custom = settings.model_copy(
        update={
            "own_wallet_addresses": "0x1111111111111111111111111111111111111111",
            "initial_chain_ids": "8453",
        }
    )
    wallets = seed_default_wallets(session, custom)
    assert len(wallets) == 1
    assert wallets[0].address == "0x1111111111111111111111111111111111111111"
    assert [n.chain_id for n in wallets[0].networks] == [8453]
    assert wallets[0].alias == "Cartera 1"
