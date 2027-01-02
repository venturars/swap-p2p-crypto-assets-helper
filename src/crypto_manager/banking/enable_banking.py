"""Proveedor Open Banking de solo lectura mediante Enable Banking (AISP registrado).

Permite leer Revolut Personal España de forma autónoma dentro de los límites PSD2,
sin credenciales bancarias, sin scraping y sin coste recurrente (modalidad de
cuentas vinculadas propias). La autorización SCA se completa una vez en el
navegador; el consentimiento puede renovarse hasta la validez máxima del ASPSP.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any
from uuid import uuid4

import requests
from Crypto.Hash import SHA256
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from sqlalchemy import select

from crypto_manager.banking.base import BankProvider
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.config.settings import Settings
from crypto_manager.models import BankAccount, BankTransaction, ImportBatch, SyncHistory
from crypto_manager.models.types import iso_utc, utcnow
from crypto_manager.repositories.audit import record_audit

_CHECKPOINT_KEY = "enable_banking_session"
_BACKOFF_SECONDS = (1, 2, 4, 8)


class EnableBankingError(RuntimeError):
    """Error de integración con la API de Enable Banking, sin secretos en el mensaje.

    Lleva ``code`` para que la capa de presentación lo distinga del resto de excepciones sin
    importar ``banking`` (contrato de fronteras).
    """

    code = "AIS_EXTERNO"


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def build_jwt(
    app_id: str, private_key_pem: bytes, *, now: int | None = None, ttl: int = 300
) -> str:
    """Construye un JWT RS256 válido para `api.enablebanking.com` (TTL máx. 86400 s)."""
    if not app_id or not private_key_pem:
        raise EnableBankingError("Falta la configuración de Enable Banking")
    issued = now if now is not None else int(time.time())
    header = {"typ": "JWT", "alg": "RS256", "kid": app_id}
    payload = {
        "iss": "enablebanking.com",
        "aud": "api.enablebanking.com",
        "iat": issued,
        "exp": issued + min(ttl, 86400),
    }
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        + "."
        + _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    )
    key = RSA.import_key(private_key_pem)
    signature = pkcs1_15.new(key).sign(SHA256.new(signing_input.encode("ascii")))
    return f"{signing_input}.{_b64url(signature)}"


def _decimal_amount(value: Any) -> Decimal:
    """Convierte un importe de la API a Decimal sin pasar por float."""
    if isinstance(value, dict):
        value = value.get("amount")
    if value is None:
        return Decimal("0.00")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise EnableBankingError("Importe no válido en la respuesta de Enable Banking") from None
    if not amount.is_finite():
        raise EnableBankingError("Importe no finito en la respuesta de Enable Banking")
    return amount


def _canonical_amount_text(value: Any) -> str:
    """Importe del payload en texto decimal canónico corto, sin exponente.

    «10.5» y «10.50» dan el mismo texto, así la escritura del importe no cambia la huella.
    """
    return format(_decimal_amount(value).normalize(), "f")


def _fingerprint(provider: str, account_id: int, tx: dict[str, Any]) -> str:
    """Huella estable de un movimiento: no depende de la posición en el listado de la API.

    Usa el identificador local de la cuenta, los campos inmutables del payload y el importe en
    forma canónica. La clave añade el identificador estable (`entry_reference`) y, cuando falta,
    el concepto (remittance unida como la construye `get_transactions`) y la contraparte (nombre
    del acreedor o deudor según la dirección), de modo que apuntes del mismo día e importe con
    conceptos distintos no colapsen. La posición varía cuando entra un movimiento nuevo o cambia
    la ventana de consulta, y con ella cambiaría la huella de los movimientos ya importados.
    """
    entry_reference = tx.get("entry_reference")
    indicator = tx.get("credit_debit_indicator")
    body: dict[str, Any] = {
        "provider": provider,
        "account_id": account_id,
        "entry_reference": entry_reference,
        "booking_date": tx.get("booking_date"),
        "value_date": tx.get("value_date"),
        "amount": _canonical_amount_text(tx.get("transaction_amount")),
        "indicator": indicator,
    }
    if not entry_reference:
        remittance = tx.get("remittance_information") or []
        creditor = (tx.get("creditor") or {}).get("name")
        debtor = (tx.get("debtor") or {}).get("name")
        body["descripcion"] = " | ".join(str(x) for x in remittance) or None
        body["contraparte"] = creditor if indicator != "CRDT" else debtor
    canonical = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class EnableBankingProvider(BankProvider):
    """Lector AIS de solo lectura sobre la API de Enable Banking."""

    def __init__(
        self,
        settings: Settings,
        session: Any = None,
        http: requests.Session | None = None,
        *,
        psu_headers: dict[str, str] | None = None,
    ) -> None:
        self.settings = settings
        self.session = session
        self.http = http or requests.Session()
        self.psu_headers = psu_headers or {}
        self._session_id: str | None = None
        self._load_checkpoint()

    def _load_checkpoint(self) -> None:
        if self.session is None:
            return
        row = self.session.execute(
            select(SyncHistory.checkpoint)
            .where(
                SyncHistory.provider == "enable_banking",
                SyncHistory.checkpoint.is_not(None),
            )
            .order_by(SyncHistory.id.desc())
            .limit(1)
        ).scalar()
        if isinstance(row, dict):
            self._session_id = row.get("session_id")

    def _save_checkpoint(
        self, status: str = "authorized", extra: dict[str, Any] | None = None
    ) -> None:
        """Guarda el estado de la sesión AIS; solo la sincronización de movimientos lleva ``success``."""
        if self.session is None:
            return
        self.session.add(
            SyncHistory(
                source_type="bank",
                provider="enable_banking",
                target=self.settings.enable_banking_aspsp_name,
                status=status,
                checkpoint={"session_id": self._session_id, **(extra or {})},
                finished_at=utcnow(),
            )
        )
        self.session.flush()

    @property
    def configured(self) -> bool:
        key_path = self.settings.enable_banking_private_key_path
        return bool(self.settings.enable_banking_app_id and key_path and key_path.is_file())

    def _private_key(self) -> bytes:
        if not self.configured:
            raise EnableBankingError(
                "Configura ENABLEBANKING_APP_ID y ENABLEBANKING_PRIVATE_KEY_PATH en .env"
            )
        assert self.settings.enable_banking_private_key_path is not None
        return self.settings.enable_banking_private_key_path.read_bytes()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        token = build_jwt(self.settings.enable_banking_app_id, self._private_key())
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "User-Agent": "crypto-manager/0.1 (local personal use)",
            **self.psu_headers,
        }
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        url = self.settings.enable_banking_api_base_url.rstrip("/") + path
        for delay in (*_BACKOFF_SECONDS, None):
            try:
                response = self.http.request(
                    method, url, headers=headers, json=json_body, params=params, timeout=30
                )
            except requests.RequestException as exc:
                if delay is None:
                    raise EnableBankingError(
                        "Error de red al contactar con Enable Banking"
                    ) from exc
                time.sleep(delay)
                continue
            if response.status_code in (429, 500, 502, 503, 504) and delay is not None:
                time.sleep(delay)
                continue
            if not response.ok:
                # El cuerpo puede incluir IBAN, nombres o importes del ASPSP: no se registra.
                raise EnableBankingError(f"Enable Banking devolvió HTTP {response.status_code}")
            try:
                return response.json()
            except ValueError as exc:
                raise EnableBankingError("Respuesta JSON inválida de Enable Banking") from exc

    def connect(self) -> None:
        """Comprueba credenciales y sesión activa; no abre sesión sin consentimiento SCA."""
        self._request("GET", "/application")
        if self._session_id:
            self._request("GET", f"/sessions/{self._session_id}")

    def start_authorization(
        self, *, redirect_url: str | None = None, state: str | None = None
    ) -> dict[str, Any]:
        """Inicia el flujo SCA y devuelve la URL que el titular debe abrir en el navegador.

        Si se pasa ``state``, se envía ese valor a Enable Banking para que el retorno
        local lo compruebe; sin él se genera uno, como antes.
        """
        valid_until = (utcnow() + timedelta(days=180)).isoformat().replace("+00:00", "Z")
        body = {
            "access": {"balances": True, "transactions": True, "valid_until": valid_until},
            "aspsp": {
                "name": self.settings.enable_banking_aspsp_name,
                "country": self.settings.enable_banking_aspsp_country,
            },
            "psu_type": "personal",
            "redirect_url": redirect_url or self.settings.enable_banking_redirect_url,
            "state": state or uuid4().hex,
        }
        return self._request("POST", "/auth", json_body=body)

    def complete_authorization(self, code: str) -> dict[str, Any]:
        """Canjea el código de retorno por una sesión AIS y guarda el identificador localmente."""
        data = self._request("POST", "/sessions", json_body={"code": code})
        self._session_id = data.get("session_id")
        if not self._session_id:
            raise EnableBankingError("Enable Banking no devolvió session_id")
        self._save_checkpoint("authorized", {"accounts": len(data.get("accounts", []))})
        return data

    def _require_session(self) -> str:
        if not self._session_id:
            raise EnableBankingError(
                "Sin sesión AIS: ejecuta start_authorization, completa el SCA y "
                "llama a complete_authorization con el código recibido"
            )
        return self._session_id

    def get_accounts(self) -> list[dict[str, Any]]:
        """Devuelve cuentas de la sesión y las registra en `bank_accounts` si hay BD."""
        data = self._request("GET", f"/sessions/{self._require_session()}")
        accounts: list[dict[str, Any]] = []
        for item in data.get("accounts_data", data.get("accounts", [])):
            if isinstance(item, str):
                detail = self._request("GET", f"/accounts/{item}/details")
            else:
                detail = item
            uid = detail.get("uid")
            if not uid:
                continue
            iban = (detail.get("account_id") or {}).get("iban") or ""
            entry = {
                "uid": uid,
                "name": detail.get("name") or detail.get("details") or "Revolut",
                "identification_hash": detail.get("identification_hash") or uid,
                "iban_last4": iban[-4:] if len(iban) >= 4 else None,
                "currency": detail.get("currency") or ASSET_EUR,
            }
            accounts.append(entry)
            if self.session is not None:
                existing = self.session.execute(
                    select(BankAccount).where(
                        BankAccount.provider == "enable_banking",
                        BankAccount.external_account_id == entry["identification_hash"],
                    )
                ).scalar_one_or_none()
                if existing is None:
                    existing = BankAccount(
                        provider="enable_banking",
                        external_account_id=entry["identification_hash"],
                        name=entry["name"],
                        iban_last4=entry["iban_last4"],
                        currency=entry["currency"],
                    )
                    self.session.add(existing)
                    self.session.flush()
                entry["id"] = existing.id
        return accounts

    def get_balances(self) -> list[dict[str, Any]]:
        """Devuelve saldos `CLBD`/`ITAV` por cuenta usando Decimal."""
        balances: list[dict[str, Any]] = []
        for account in self.get_accounts():
            data = self._request("GET", f"/accounts/{account['uid']}/balances")
            for balance in data.get("balances", []):
                amount = _decimal_amount(balance.get("balance_amount"))
                balances.append(
                    {
                        "account_uid": account["uid"],
                        "account_id": account.get("id"),
                        "balance_type": balance.get("balance_type"),
                        "currency": (balance.get("balance_amount") or {}).get("currency")
                        or ASSET_EUR,
                        "amount": amount,
                    }
                )
        return balances

    def get_transactions(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
        *,
        account_uid: str | None = None,
        strategy: str | None = None,
    ) -> list[dict[str, Any]]:
        """Obtiene movimientos con paginación por `continuation_key` e importes Decimal."""
        self._require_session()
        uids = [account_uid] if account_uid else [a["uid"] for a in self.get_accounts()]
        params_base: dict[str, Any] = {}
        if start_date:
            params_base["date_from"] = start_date.isoformat()
        if end_date:
            params_base["date_to"] = end_date.isoformat()
        if strategy:
            params_base["strategy"] = strategy
        result: list[dict[str, Any]] = []
        for uid in uids:
            params = dict(params_base)
            while True:
                data = self._request("GET", f"/accounts/{uid}/transactions", params=params)
                for tx in data.get("transactions", []):
                    raw_amount = tx.get("transaction_amount") or {}
                    currency = raw_amount.get("currency") or ASSET_EUR
                    if currency != ASSET_EUR:
                        raise EnableBankingError(
                            "Enable Banking devolvió un movimiento en divisa distinta de EUR"
                        )
                    try:
                        date.fromisoformat(str(tx.get("booking_date")))
                        if tx.get("value_date"):
                            date.fromisoformat(str(tx["value_date"]))
                    except (TypeError, ValueError):
                        raise EnableBankingError(
                            "Fecha no válida en la respuesta de Enable Banking"
                        ) from None
                    indicator = tx.get("credit_debit_indicator")
                    direction = "incoming" if indicator == "CRDT" else "outgoing"
                    # El signo sigue la dirección: entradas positivas, salidas negativas.
                    amount = _decimal_amount(raw_amount).copy_abs()
                    if direction == "outgoing":
                        amount = -amount
                    creditor = (tx.get("creditor") or {}).get("name")
                    debtor = (tx.get("debtor") or {}).get("name")
                    remittance = tx.get("remittance_information") or []
                    result.append(
                        {
                            "account_uid": uid,
                            "entry_reference": tx.get("entry_reference"),
                            "booking_date": tx.get("booking_date"),
                            "value_date": tx.get("value_date"),
                            "amount_eur": amount,
                            "currency": currency,
                            "direction": direction,
                            "status": "completed" if tx.get("status") == "BOOK" else "pending",
                            "description": " | ".join(str(x) for x in remittance) or None,
                            "counterparty_name": creditor if direction == "outgoing" else debtor,
                            "raw_payload": tx,
                        }
                    )
                continuation = data.get("continuation_key")
                if not continuation:
                    break
                params["continuation_key"] = continuation
        return result

    def sync_transactions(
        self,
        start_date: date | None = None,
        end_date: date | None = None,
        *,
        account_uid: str | None = None,
        strategy: str | None = None,
    ) -> dict[str, Decimal | int]:
        """Inserta movimientos nuevos en `bank_transactions` con idempotencia por huella."""
        if self.session is None:
            raise EnableBankingError("Se requiere una sesión de base de datos para sincronizar")
        started = utcnow()
        rows = self.get_transactions(
            start_date, end_date, account_uid=account_uid, strategy=strategy
        )
        accounts = {a["uid"]: a for a in self.get_accounts()}
        eur_balance: Decimal | None = None
        for balance in self.get_balances():
            if balance["currency"] == ASSET_EUR and balance["balance_type"] in {"CLBD", "ITAV"}:
                eur_balance = balance["amount"]
                break
        batch = ImportBatch(
            source_type="bank",
            provider="enable_banking",
            source_format="ais",
            row_count=len(rows),
            started_at=started,
            summary_json={"eur_balance": str(eur_balance)} if eur_balance is not None else None,
        )
        account_by_uid = accounts
        self.session.add(batch)
        self.session.flush()
        inserted = 0
        duplicates = 0
        for row in rows:
            account = account_by_uid.get(row["account_uid"])
            account_id = account.get("id") if account else None
            if account_id is None:
                db_account = self.session.scalars(
                    select(BankAccount).where(BankAccount.provider == "enable_banking")
                ).first()
                if db_account is None:
                    raise EnableBankingError("No hay cuenta bancaria registrada para la sesión AIS")
                account_id = db_account.id
            fingerprint = _fingerprint("enable_banking", account_id, row["raw_payload"])
            exists = self.session.execute(
                select(BankTransaction.id).where(BankTransaction.fingerprint == fingerprint)
            ).scalar_one_or_none()
            if exists is not None:
                duplicates += 1
                continue
            tx = BankTransaction(
                account_id=account_id,
                import_batch_id=batch.id,
                booking_date=date.fromisoformat(row["booking_date"]),
                value_date=date.fromisoformat(row["value_date"]) if row["value_date"] else None,
                description=row["description"],
                counterparty_name=row["counterparty_name"],
                amount_eur=row["amount_eur"],
                currency=row["currency"],
                status=row["status"],
                direction=row["direction"],
                fingerprint=fingerprint,
                raw_payload=row["raw_payload"],
            )
            self.session.add(tx)
            self.session.flush()
            record_audit(
                self.session,
                "bank_transaction",
                str(tx.id),
                "create",
                None,
                {"fingerprint": fingerprint, "source": "enable_banking"},
            )
            inserted += 1
        batch.inserted_count = inserted
        batch.duplicate_count = duplicates
        batch.finished_at = utcnow()
        self.session.add(
            SyncHistory(
                source_type="bank",
                provider="enable_banking",
                target=self.settings.enable_banking_aspsp_name,
                status="success",
                records_inserted=inserted,
                records_skipped=duplicates,
                started_at=started,
                finished_at=utcnow(),
            )
        )
        self.session.flush()
        return {"inserted": inserted, "duplicates": duplicates, "total": len(rows)}

    def get_connection_status(self) -> dict[str, Any]:
        """Devuelve estado de configuración y sesión, sin exponer claves ni tokens."""
        return {
            "provider": "enable_banking",
            "configured": self.configured,
            "has_session": bool(self._session_id),
            "aspsp": f"{self.settings.enable_banking_aspsp_name} ({self.settings.enable_banking_aspsp_country})",
            "mode": "read_only_ais",
        }

    def disconnect(self) -> None:
        """Elimina la sesión AIS remota y el checkpoint local."""
        if self._session_id:
            try:
                self._request("DELETE", f"/sessions/{self._session_id}")
            finally:
                self._session_id = None
                self._save_checkpoint("revoked", {"revoked_at": iso_utc(utcnow())})
