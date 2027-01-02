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

from crypto_manager.banking.enable_banking import (
    EnableBankingError,
    EnableBankingProvider,
    _fingerprint,
    build_jwt,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    BankAccount,
    BankTransaction,
    ImportBatch,
    SyncHistory,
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
    assert [tx["amount_eur"] for tx in txs] == [Decimal("1500.50"), Decimal("-200.25")]
    assert [tx["direction"] for tx in txs] == ["incoming", "outgoing"]
    assert txs[0]["counterparty_name"] == "Ana"
    assert txs[1]["counterparty_name"] == "Carlos"

    provider.disconnect()
    assert ("DELETE", "/sessions/sess-1", None, None) in http.calls
    assert provider.get_connection_status()["has_session"] is False


def test_get_transactions_asigna_signo_por_direccion(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    # Escenario 1 y CB-05: CRDT queda en positivo; DBIT y cualquier otro indicador, en negativo.
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")

    movimientos = provider.get_transactions(account_uid="acc-1")
    por_ref = {m["entry_reference"]: m for m in movimientos}
    assert por_ref["ref-1"]["amount_eur"] == Decimal("1500.50")
    assert por_ref["ref-1"]["direction"] == "incoming"
    assert por_ref["ref-2"]["amount_eur"] == Decimal("-200.25")
    assert por_ref["ref-2"]["direction"] == "outgoing"
    assert all(isinstance(m["amount_eur"], Decimal) for m in movimientos)

    http.handlers[("GET", "/accounts/acc-1/transactions")] = {
        "transactions": [
            {
                "entry_reference": "ref-3",
                "booking_date": "2026-06-12",
                "transaction_amount": {"currency": "EUR", "amount": "5.00"},
                "credit_debit_indicator": "XYZ",
                "status": "BOOK",
            }
        ],
        "continuation_key": None,
    }
    otro = provider.get_transactions(account_uid="acc-1")
    assert otro[0]["amount_eur"] == Decimal("-5.00")
    assert otro[0]["direction"] == "outgoing"


def test_fingerprint_estable_si_entra_un_movimiento_nuevo(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    """Una nueva transacción no desplaza la huella de las ya importadas (sin duplicados).

    El reimportar con otra escritura del importe («1500.5» y «200.250») tampoco la cambia:
    el canonizado mantiene la huella estable y los apuntes cuentan como duplicados.
    """
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")

    first = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert first["inserted"] == 2
    huellas = {r.fingerprint for r in session.scalars(select(BankTransaction)).all()}

    nuevo = {
        "entry_reference": "ref-nuevo",
        "booking_date": "2026-06-12",
        "transaction_amount": {"currency": "EUR", "amount": "12.34"},
        "credit_debit_indicator": "CRDT",
        "status": "BOOK",
    }
    anteriores = [
        {
            "entry_reference": "ref-1",
            "booking_date": "2026-06-10",
            "value_date": "2026-06-10",
            "transaction_amount": {"currency": "EUR", "amount": "1500.5"},
            "credit_debit_indicator": "CRDT",
            "status": "BOOK",
        },
        {
            "entry_reference": "ref-2",
            "booking_date": "2026-06-11",
            "value_date": "2026-06-11",
            "transaction_amount": {"currency": "EUR", "amount": "200.250"},
            "credit_debit_indicator": "DEBT",
            "status": "BOOK",
        },
    ]
    http.handlers[("GET", "/accounts/acc-1/transactions")] = lambda _body, params: FakeResponse(
        {"transactions": [nuevo, *anteriores], "continuation_key": None}
    )

    second = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert second["inserted"] == 1
    assert second["duplicates"] == 2
    assert huellas <= {r.fingerprint for r in session.scalars(select(BankTransaction)).all()}
    assert len(session.scalars(select(BankTransaction)).all()) == 3


def test_fingerprint_sigue_el_importe_bruto_de_la_api(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    # RNF-02: el fingerprint se calcula con el importe bruto del payload, no con el signo guardado.
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")
    provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))

    esperado = _fingerprint(
        "enable_banking",
        1,
        {
            "entry_reference": "ref-2",
            "booking_date": "2026-06-11",
            "value_date": "2026-06-11",
            "transaction_amount": {"currency": "EUR", "amount": "200.25"},
            "credit_debit_indicator": "DEBT",
            "status": "BOOK",
            "creditor": {"name": "Carlos"},
            "remittance_information": [],
        },
    )
    fila = session.scalars(
        select(BankTransaction).where(BankTransaction.fingerprint == esperado)
    ).one()
    assert fila.amount_eur == Decimal("-200.25")


def test_fingerprint_canoniza_la_escritura_del_importe() -> None:
    # Escenario 1: «10.5» y «10.50» producen la misma huella.
    base = {
        "entry_reference": "ref-canon",
        "booking_date": "2026-06-12",
        "value_date": None,
        "transaction_amount": {"currency": "EUR", "amount": "10.5"},
        "credit_debit_indicator": "CRDT",
    }
    variante = {**base, "transaction_amount": {"currency": "EUR", "amount": "10.50"}}
    assert _fingerprint("enable_banking", 1, base) == _fingerprint("enable_banking", 1, variante)


def test_sync_duplica_el_apunte_con_importe_equivalente(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    # Escenario 1: el segundo apunte con importe equivalente se cuenta como duplicado.
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")
    apuntes = [
        {
            "entry_reference": "ref-canon",
            "booking_date": "2026-06-12",
            "transaction_amount": {"currency": "EUR", "amount": importe},
            "credit_debit_indicator": "CRDT",
            "status": "BOOK",
        }
        for importe in ("10.5", "10.50")
    ]
    http.handlers[("GET", "/accounts/acc-1/transactions")] = {
        "transactions": apuntes,
        "continuation_key": None,
    }

    resultado = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert resultado["inserted"] == 1
    assert resultado["duplicates"] == 1
    assert len(session.scalars(select(BankTransaction)).all()) == 1


def test_fingerprint_sin_identificador_usa_concepto_y_contraparte() -> None:
    # Escenario 2: sin entry_reference la clave añade concepto y contraparte.
    base = {
        "booking_date": "2026-06-12",
        "transaction_amount": {"currency": "EUR", "amount": "10.00"},
        "credit_debit_indicator": "CRDT",
        "debtor": {"name": "Ana"},
        "remittance_information": ["Café"],
    }
    otro_concepto = {**base, "remittance_information": ["Libro"]}
    otra_contraparte = {**base, "debtor": {"name": "Bruno"}}
    misma = _fingerprint("enable_banking", 1, dict(base))
    assert _fingerprint("enable_banking", 1, otro_concepto) != misma
    assert _fingerprint("enable_banking", 1, otra_contraparte) != misma
    assert _fingerprint("enable_banking", 1, dict(base)) == misma


def test_sync_apuntes_sin_identificador_ni_datos_cuentan_como_duplicado(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    # CB-01: sin referencia, concepto ni contraparte la huella se decide por los demás campos.
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")
    apunte = {
        "booking_date": "2026-06-12",
        "transaction_amount": {"currency": "EUR", "amount": "7.00"},
        "credit_debit_indicator": "CRDT",
        "status": "BOOK",
    }
    http.handlers[("GET", "/accounts/acc-1/transactions")] = {
        "transactions": [apunte, dict(apunte)],
        "continuation_key": None,
    }

    resultado = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert resultado["inserted"] == 1
    assert resultado["duplicates"] == 1
    assert len(session.scalars(select(BankTransaction)).all()) == 1


def test_divisa_o_fecha_invalidas_fallan_sin_importar(
    rsa_key: tuple[Settings, RSA.RsaKey], session: Session
) -> None:
    # RF-03 y escenario 4: un apunte en USD o sin fecha de apunte aborta la sincronización.
    cfg, _ = rsa_key
    http = _http_with_session()
    provider = EnableBankingProvider(cfg, session, http=http)
    provider.complete_authorization("code-from-callback")

    http.handlers[("GET", "/accounts/acc-1/transactions")] = {
        "transactions": [
            {
                "entry_reference": "ref-usd",
                "booking_date": "2026-06-12",
                "transaction_amount": {"currency": "USD", "amount": "10.00"},
                "credit_debit_indicator": "CRDT",
                "status": "BOOK",
            }
        ],
        "continuation_key": None,
    }
    with pytest.raises(EnableBankingError, match="divisa distinta de EUR"):
        provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert session.scalars(select(BankTransaction)).all() == []

    http.handlers[("GET", "/accounts/acc-1/transactions")] = {
        "transactions": [
            {
                "entry_reference": "ref-sin-fecha",
                "transaction_amount": {"currency": "EUR", "amount": "10.00"},
                "credit_debit_indicator": "CRDT",
                "status": "BOOK",
            }
        ],
        "continuation_key": None,
    }
    with pytest.raises(EnableBankingError, match="Fecha no válida"):
        provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
    assert session.scalars(select(BankTransaction)).all() == []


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
