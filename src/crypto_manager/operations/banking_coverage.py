"""Regla de cobertura de 90 días para la banca: AIS solo cubre la ventana PSD2.

Enable Banking ofrece como máximo 90 días de historial tras la ventana inicial de
consentimiento. La cobertura se mide desde la última sincronización bancaria correcta,
sea AIS o importación de extracto CSV/XLSX, y no desde la fecha del último movimiento.
Sin sincronización correcta o con una de hace más de 90 días, la sincronización por AIS
queda bloqueada y se pide un extracto CSV/XLSX actualizado. La importación de extractos
no se bloquea nunca: sigue disponible para cerrar el hueco en cualquier momento.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.models import BankTransaction, SyncHistory
from crypto_manager.models.types import as_utc, to_madrid
from crypto_manager.operations.errors import DomainError

AIS_COVERAGE_DAYS = 90
AIS_GAP_CODE = "BANCA_HUECO_90_DIAS"

# Proveedores bancarios que cuentan como sincronización y su origen de cobertura.
_SYNC_SOURCES = {"enable_banking": "ais", "revolut": "csv"}
_SOURCE_LABELS = {"ais": "sincronización AIS", "csv": "importación de extracto CSV/XLSX"}


def _last_successful_sync(session: Session) -> tuple[datetime, str] | None:
    """Devuelve ``(finished_at, origen)`` de la sincronización bancaria correcta más reciente."""
    row = session.execute(
        select(SyncHistory.finished_at, SyncHistory.provider)
        .where(
            SyncHistory.source_type == "bank",
            SyncHistory.status == "success",
            SyncHistory.finished_at.is_not(None),
            SyncHistory.provider.in_(tuple(_SYNC_SOURCES)),
        )
        .order_by(SyncHistory.finished_at.desc(), SyncHistory.id.desc())
        .limit(1)
    ).first()
    if row is None:
        return None
    return as_utc(row.finished_at), _SYNC_SOURCES[row.provider]


def coverage_status(session: Session, *, today: date | None = None) -> dict[str, Any]:
    """Calcula la cobertura del historial bancario respecto a hoy.

    Mide el hueco desde la última sincronización bancaria correcta (AIS o CSV/XLSX).
    Devuelve ``requires_csv`` (True si no hay sincronización correcta o es de hace más
    de 90 días), ``ais_allowed`` (su negación), la fecha de corte, la fecha y el origen
    de esa sincronización y el último ``booking_date`` como dato informativo. Con
    ``today`` se fija la fecha de referencia para pruebas.
    """
    reference = today or date.today()
    cutoff = reference - timedelta(days=AIS_COVERAGE_DAYS)
    last_booking = session.scalar(select(func.max(BankTransaction.booking_date)))
    count = int(session.scalar(select(func.count(BankTransaction.id))) or 0)

    last_sync = _last_successful_sync(session)
    last_sync_at = last_sync[0] if last_sync else None
    last_sync_source = last_sync[1] if last_sync else None
    last_sync_date = to_madrid(last_sync_at).date() if last_sync_at else None
    gap_days = None if last_sync_date is None else (reference - last_sync_date).days
    requires_csv = last_sync_date is None or gap_days > AIS_COVERAGE_DAYS

    if last_sync_date is None:
        message = (
            "No hay ninguna sincronización bancaria correcta registrada: importa un extracto "
            "CSV/XLSX actualizado antes de usar la conexión AIS (cobertura máxima de 90 días)."
        )
    elif requires_csv:
        message = (
            f"La última sincronización bancaria correcta es del {last_sync_date.isoformat()} "
            f"por {_SOURCE_LABELS[last_sync_source]} ({gap_days} días sin sincronizar, "
            f"más de {AIS_COVERAGE_DAYS} días): importa un extracto CSV/XLSX actualizado "
            "antes de sincronizar por AIS."
        )
    else:
        message = (
            f"Última sincronización bancaria correcta el {last_sync_date.isoformat()} "
            f"por {_SOURCE_LABELS[last_sync_source]}: la sincronización AIS está disponible "
            f"dentro de la ventana de {AIS_COVERAGE_DAYS} días."
        )

    return {
        "as_of": reference,
        "cutoff": cutoff,
        "max_ais_days": AIS_COVERAGE_DAYS,
        "transaction_count": count,
        "last_booking_date": last_booking,
        "last_sync_at": last_sync_at,
        "last_sync_date": last_sync_date,
        "last_sync_source": last_sync_source,
        "gap_days": gap_days,
        "requires_csv": requires_csv,
        "ais_allowed": not requires_csv,
        "csv_import_allowed": True,
        "message": message,
    }


def require_ais_allowed(session: Session, *, today: date | None = None) -> dict[str, Any]:
    """Bloquea la sincronización AIS cuando el hueco supera 90 días o no hay sincronización correcta."""
    status = coverage_status(session, today=today)
    if not status["ais_allowed"]:
        raise DomainError(status["message"], code=AIS_GAP_CODE)
    return status
