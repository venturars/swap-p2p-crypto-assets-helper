"""Exportadores sin pérdida de precisión: Decimal a cadena, nunca float."""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import get_settings
from crypto_manager.documents.service import DocumentService
from crypto_manager.models import CashMovement, Operation
from crypto_manager.repositories.audit import record_audit
from crypto_manager.repositories.retention import active_filter


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, float):
        raise ValueError("Valor float rechazado en exportación; use Decimal")
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date, UUID)):
        return value.isoformat()
    if isinstance(value, Enum):
        return str(value.value)
    if isinstance(value, (dict, list)):
        return str(value)
    return value


def export_rows(
    rows: Sequence[Mapping[str, Any]],
    fmt: str,
    path: Path,
    sheet_title: str = "Data",
) -> Path:
    """Escribe filas en CSV (UTF-8 BOM) o XLSX (openpyxl), con Decimal como texto."""
    fmt = fmt.lower().strip()
    if fmt not in {"csv", "xlsx"}:
        raise ValueError("Formato no soportado; use 'csv' o 'xlsx'")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = [{key: _cell(value) for key, value in row.items()} for row in rows]
    headers = list(dict.fromkeys(key for row in normalized for key in row.keys()))

    if fmt == "csv":
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=headers)
            writer.writeheader()
            writer.writerows(normalized)
        return path

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = sheet_title[:31] or "Data"
    sheet.append(headers)
    for row in normalized:
        sheet.append([row.get(header, "") for header in headers])
    book.save(path)
    return path


def export_operations(session: Session, path: Path, fmt: str = "csv") -> Path:
    """Exporta operaciones con IDs y campos fiscales para trazabilidad.

    No incluye ``counterparty_id`` (RNF-12, DP-01): la exportación no necesita la contraparte.
    """
    ops = session.scalars(
        select(Operation)
        .where(active_filter(session, "operations", Operation.id))
        .order_by(Operation.occurred_at)
    ).all()
    _audit_export(session, "operations", len(ops), fmt)
    rows = [
        {
            "id": op.id,
            "operation_type": op.operation_type,
            "status": op.status,
            "occurred_at": op.occurred_at,
            "eur_amount": op.eur_amount,
            "crypto_amount": op.crypto_amount,
            "asset_id": op.asset_id,
            "exchange_rate": op.exchange_rate,
            "fee_eur": op.fee_eur,
            "fee_crypto": op.fee_crypto,
            "tax_classification": op.tax_classification,
            "tax_notes": op.tax_notes,
            "description": op.description,
            "notes": op.notes,
            "created_at": op.created_at,
        }
        for op in ops
    ]
    return export_rows(rows, fmt, path, sheet_title="Operaciones")


def export_cash_movements(session: Session, path: Path, fmt: str = "csv") -> Path:
    """Exporta movimientos de efectivo con IDs de operación y documento.

    No incluye la referencia de contraparte (RNF-12, DP-01): es un dato personal que la
    exportación no necesita.
    """
    movements = session.scalars(
        select(CashMovement)
        .where(active_filter(session, "cash_movements", CashMovement.id))
        .order_by(CashMovement.occurred_at)
    ).all()
    _audit_export(session, "cash_movements", len(movements), fmt)
    rows = [
        {
            "id": mov.id,
            "occurred_at": mov.occurred_at,
            "direction": mov.direction,
            "amount_eur": mov.amount_eur,
            "operation_id": mov.operation_id,
            "description": mov.description,
            "document_id": mov.document_id,
            "created_at": mov.created_at,
        }
        for mov in movements
    ]
    return export_rows(rows, fmt, path, sheet_title="Efectivo")


def export_documents_inventory(session: Session, path: Path, fmt: str = "csv") -> Path:
    """Exporta el inventario de documentos con SHA-256 y operación asociada."""
    rows = DocumentService(get_settings(), session).inventory_rows()
    _audit_export(session, "documents", len(rows), fmt)
    return export_rows(rows, fmt, path, sheet_title="Documentos")


def _audit_export(session: Session, entity_type: str, count: int, fmt: str) -> None:
    """Deja traza de cada exportación sin valores personales ni nombres de fichero."""
    record_audit(
        session,
        "export",
        entity_type,
        "export",
        None,
        {"entity_type": entity_type, "rows": count, "format": fmt.lower()},
        reason="Exportación local",
    )
    session.flush()
