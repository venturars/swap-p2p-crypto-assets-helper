"""Importación de extractos CSV/XLSX de Revolut, sin credenciales ni scraping.

Las cabeceras se fijan con el extracto de muestra facilitado por el titular:
``Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance``.
El acceso directo a la API de Revolut requiere ser TPP autorizado eIDAS/PSD2 y se
realiza, en su caso, mediante ``EnableBankingProvider``; este módulo solo lee
ficheros locales, detecta duplicados por huella y guarda trazabilidad hasta el
fichero de origen. No se inventan columnas, importes ni contrapartes.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.banking.base import BankProvider
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.models import BankAccount, BankTransaction, ImportBatch, SyncHistory
from crypto_manager.models.types import utcnow
from crypto_manager.repositories.audit import record_audit

# Cabeceras del extracto de muestra; se aceptan en cualquier orden y con columnas extra.
EXPECTED_HEADERS = (
    "Type",
    "Product",
    "Started Date",
    "Completed Date",
    "Description",
    "Amount",
    "Fee",
    "Currency",
    "State",
    "Balance",
)
REQUIRED_HEADERS = frozenset(
    {"Started Date", "Completed Date", "Description", "Amount", "Currency", "State", "Balance"}
)
_KNOWN_STATES = {"COMPLETED", "PENDING"}
MAX_STATEMENT_BYTES = 10 * 1024 * 1024


class StatementImportError(RuntimeError):
    """Error al leer o validar un extracto, sin exponer datos personales."""

    def __init__(self, message: str, *, code: str = "EXTRACTO_NO_VALIDO") -> None:
        super().__init__(message)
        self.code = code


def _decimal(value: Any, field: str, row_number: int, *, required: bool = False) -> Decimal | None:
    """Convierte una celda numérica a Decimal sin pasar por float."""
    text = "" if value is None else str(value).strip()
    if not text:
        if required:
            raise StatementImportError(
                f"Fila {row_number}: falta {field}", code="EXTRACTO_FILA_INVALIDA"
            )
        return None
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise StatementImportError(
            f"Fila {row_number}: {field} no es un número válido",
            code="EXTRACTO_FILA_INVALIDA",
        ) from exc
    if not amount.is_finite():
        raise StatementImportError(
            f"Fila {row_number}: {field} no es un número válido",
            code="EXTRACTO_FILA_INVALIDA",
        )
    return amount


def _cell_date(value: Any, field: str, row_number: int) -> date | None:
    """Fecha de una celda CSV (texto) o XLSX (fecha/texto)."""
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise StatementImportError(
        f"Fila {row_number}: {field} no es una fecha válida", code="EXTRACTO_FILA_INVALIDA"
    )


def _read_csv(file_bytes: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise StatementImportError(
            "El CSV no está codificado en UTF-8", code="EXTRACTO_NO_LEIBLE"
        ) from exc
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() if h else "" for h in (reader.fieldnames or [])]
    rows = [
        {(k.strip() if k else ""): v for k, v in row.items() if k is not None}
        for row in reader
        if any((v or "").strip() for v in row.values() if isinstance(v, str))
    ]
    return headers, rows


def _read_xlsx(file_bytes: bytes) -> tuple[list[str], list[dict[str, Any]]]:
    try:
        book = load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    except Exception as exc:
        raise StatementImportError(
            "El fichero XLSX no es legible", code="EXTRACTO_NO_LEIBLE"
        ) from exc
    try:
        sheet = book.active
        iterator = sheet.iter_rows(values_only=True)
        try:
            header_row = next(iterator)
        except StopIteration as exc:
            raise StatementImportError(
                "El XLSX no tiene fila de cabeceras", code="EXTRACTO_CABECERAS_INVALIDAS"
            ) from exc
        headers = [str(cell).strip() if cell is not None else "" for cell in header_row]
        rows: list[dict[str, Any]] = []
        for cells in iterator:
            if all(cell is None or str(cell).strip() == "" for cell in cells):
                continue
            rows.append(
                {
                    headers[index]: cells[index]
                    for index in range(min(len(headers), len(cells)))
                    if headers[index]
                }
            )
        return headers, rows
    finally:
        book.close()


def _fingerprint(row: dict[str, Any], account_key: str, occurrence: int) -> str:
    """Huella estable de una fila: no depende del nombre del fichero ni del orden."""
    canonical = json.dumps(
        {
            "provider": "revolut",
            "account_key": account_key,
            "type": row["type"],
            "product": row["product"],
            "started": row["started_raw"],
            "completed": row["completed_raw"],
            "description": row["description"],
            "amount": str(row["amount_eur"]),
            "fee": str(row["fee"]),
            "currency": row["currency"],
            "state": row["state"],
            "balance": str(row["balance"]),
            "occurrence": occurrence,
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_statement(file_bytes: bytes, original_filename: str) -> dict[str, Any]:
    """Parsea un extracto CSV/XLSX de Revolut a diccionarios con importes Decimal.

    Lanza ``StatementImportError`` si el formato, las cabeceras o las filas no
    coincide con el extracto de muestra; nunca rellena datos ausentes.
    """
    suffix = Path(original_filename).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise StatementImportError(
            "Formato de extracto no soportado: use .csv o .xlsx",
            code="EXTRACTO_FORMATO_NO_SOPORTADO",
        )
    if not file_bytes:
        raise StatementImportError("El extracto está vacío", code="EXTRACTO_NO_LEIBLE")
    if len(file_bytes) > MAX_STATEMENT_BYTES:
        raise StatementImportError(
            "El extracto supera el tamaño máximo de 10 MB", code="EXTRACTO_DEMASIADO_GRANDE"
        )

    headers, raw_rows = _read_csv(file_bytes) if suffix == ".csv" else _read_xlsx(file_bytes)
    missing = sorted(REQUIRED_HEADERS - set(headers))
    if missing:
        raise StatementImportError(
            "Faltan cabeceras del extracto de Revolut: " + ", ".join(missing),
            code="EXTRACTO_CABECERAS_INVALIDAS",
        )
    if not raw_rows:
        raise StatementImportError("El extracto no contiene movimientos", code="EXTRACTO_VACIO")

    parsed: list[dict[str, Any]] = []
    skipped = 0
    seen: dict[str, int] = defaultdict(int)
    for row_number, raw in enumerate(raw_rows, start=2):
        currency = str(raw.get("Currency") or "").strip().upper()
        if currency != ASSET_EUR:
            raise StatementImportError(
                f"Fila {row_number}: solo se admiten movimientos en EUR",
                code="EXTRACTO_MONEDA_NO_SOPORTADA",
            )
        state = str(raw.get("State") or "").strip().upper()
        if state not in _KNOWN_STATES:
            skipped += 1
            continue
        started = _cell_date(raw.get("Started Date"), "Started Date", row_number)
        completed = _cell_date(raw.get("Completed Date"), "Completed Date", row_number)
        booking_date = completed or started
        if booking_date is None:
            raise StatementImportError(
                f"Fila {row_number}: falta la fecha de registro", code="EXTRACTO_FILA_INVALIDA"
            )
        amount = _decimal(raw.get("Amount"), "Amount", row_number, required=True)
        assert amount is not None
        fee = _decimal(raw.get("Fee"), "Fee", row_number) or Decimal("0.00")
        balance = _decimal(raw.get("Balance"), "Balance", row_number, required=True)
        assert balance is not None
        product = str(raw.get("Product") or "").strip()
        account_key = (
            f"revolut-{product.lower()}-{currency.lower()}"
            if product
            else f"revolut-{currency.lower()}"
        )
        description = str(raw.get("Description") or "").strip() or None
        core = {
            "type": str(raw.get("Type") or "").strip(),
            "product": product,
            "started_raw": ""
            if raw.get("Started Date") is None
            else str(raw["Started Date"]).strip(),
            "completed_raw": ""
            if raw.get("Completed Date") is None
            else str(raw["Completed Date"]).strip(),
            "description": description,
            "amount_eur": amount,
            "fee": fee,
            "currency": currency,
            "state": state,
            "balance": balance,
        }
        core_key = json.dumps(core, sort_keys=True, default=str)
        occurrence = seen[core_key] + 1
        seen[core_key] = occurrence
        parsed.append(
            {
                **core,
                "account_key": account_key,
                "booking_date": booking_date,
                "value_date": completed,
                "direction": "outgoing" if amount < 0 else "incoming",
                "status": "completed" if state == "COMPLETED" else "pending",
                "fingerprint": _fingerprint(core, account_key, occurrence),
                "raw_payload": {
                    header: ("" if raw.get(header) is None else str(raw[header]))
                    for header in headers
                    if header
                },
            }
        )

    # El saldo del extracto es el de la última fila en orden cronológico, no una suma inventada.
    latest = max(
        enumerate(parsed),
        key=lambda item: (item[1]["booking_date"], item[1]["completed_raw"], item[0]),
    )[1]
    return {
        "source_format": suffix.lstrip("."),
        "source_file": original_filename,
        "rows": parsed,
        "row_count": len(parsed),
        "skipped_count": skipped,
        "eur_balance": latest["balance"],
    }


def save_statement(
    session: Session, parsed: dict[str, Any], original_filename: str
) -> dict[str, Any]:
    """Persiste un extracto ya parseado con idempotencia por huella y trazabilidad."""
    started = utcnow()
    rows: list[dict[str, Any]] = parsed["rows"]
    batch = ImportBatch(
        source_type="bank",
        provider="revolut",
        source_file=original_filename[:255],
        source_format=parsed["source_format"],
        row_count=parsed["row_count"],
        started_at=started,
        summary_json={"eur_balance": str(parsed["eur_balance"])}
        if parsed["eur_balance"] is not None
        else None,
    )
    session.add(batch)
    session.flush()

    accounts: dict[str, BankAccount] = {}
    inserted = 0
    duplicates = 0
    for row in rows:
        account = accounts.get(row["account_key"])
        if account is None:
            account = session.scalars(
                select(BankAccount).where(
                    BankAccount.provider == "revolut",
                    BankAccount.external_account_id == row["account_key"],
                )
            ).first()
            if account is None:
                currency = row["currency"]
                label = "Revolut Current" if row["product"].lower() == "current" else "Revolut"
                account = BankAccount(
                    provider="revolut",
                    external_account_id=row["account_key"],
                    name=f"{label} ({currency})",
                    currency=currency,
                )
                session.add(account)
                session.flush()
            accounts[row["account_key"]] = account
        exists = session.execute(
            select(BankTransaction.id).where(BankTransaction.fingerprint == row["fingerprint"])
        ).scalar_one_or_none()
        if exists is not None:
            duplicates += 1
            continue
        tx = BankTransaction(
            account_id=account.id,
            provider="revolut",
            import_batch_id=batch.id,
            source_file=original_filename[:255],
            source_format=parsed["source_format"],
            booking_date=row["booking_date"],
            value_date=row["value_date"],
            description=row["description"],
            amount_eur=row["amount_eur"],
            currency=row["currency"],
            status=row["status"],
            direction=row["direction"],
            fingerprint=row["fingerprint"],
            raw_payload=row["raw_payload"],
        )
        session.add(tx)
        session.flush()
        record_audit(
            session,
            "bank_transaction",
            str(tx.id),
            "create",
            None,
            {
                "fingerprint": row["fingerprint"],
                "source": "statement",
                "source_file": original_filename[:255],
            },
        )
        inserted += 1

    batch.inserted_count = inserted
    batch.duplicate_count = duplicates
    batch.finished_at = utcnow()
    session.add(
        SyncHistory(
            source_type="bank",
            provider="revolut",
            target=original_filename[:128],
            status="success",
            records_inserted=inserted,
            records_skipped=duplicates,
            started_at=started,
            finished_at=utcnow(),
        )
    )
    session.flush()
    return {
        "source_file": original_filename,
        "source_format": parsed["source_format"],
        "row_count": parsed["row_count"],
        "inserted": inserted,
        "duplicates": duplicates,
        "skipped": parsed["skipped_count"],
        "eur_balance": str(parsed["eur_balance"]),
    }


class RevolutStatementProvider(BankProvider):
    """Proveedor sin estado ni credenciales para importar extractos locales."""

    PROVIDER_NAME = "revolut"

    def import_bytes(
        self,
        file_bytes: bytes,
        original_filename: str,
        *,
        session: Session | None = None,
    ) -> dict[str, Any]:
        """Parsea el extracto y, si recibe sesión, lo guarda en la base local."""
        parsed = parse_statement(file_bytes, original_filename)
        if session is None:
            return {
                "source_file": original_filename,
                "source_format": parsed["source_format"],
                "row_count": parsed["row_count"],
                "inserted": 0,
                "duplicates": 0,
                "skipped": parsed["skipped_count"],
                "eur_balance": str(parsed["eur_balance"]),
            }
        return save_statement(session, parsed, original_filename)

    def import_file(self, path: Path | str, *, session: Session | None = None) -> dict[str, Any]:
        """Lee un fichero local y delega en ``import_bytes``."""
        file_path = Path(path)
        return self.import_bytes(file_path.read_bytes(), file_path.name, session=session)

    def connect(self) -> None:
        raise NotImplementedError("El acceso AIS se realiza mediante EnableBankingProvider")

    def get_accounts(self) -> list[dict[str, Any]]:
        raise NotImplementedError("El acceso AIS se realiza mediante EnableBankingProvider")

    def get_balances(self) -> list[dict[str, Any]]:
        raise NotImplementedError("El acceso AIS se realiza mediante EnableBankingProvider")

    def get_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("El acceso AIS se realiza mediante EnableBankingProvider")

    def sync_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> dict[str, Decimal | int]:
        raise NotImplementedError("El acceso AIS se realiza mediante EnableBankingProvider")

    def get_connection_status(self) -> dict[str, Any]:
        return {
            "provider": self.PROVIDER_NAME,
            "status": "statement_import_only",
            "connected": False,
        }

    def disconnect(self) -> None:
        raise NotImplementedError("Este proveedor no mantiene sesión AIS")
