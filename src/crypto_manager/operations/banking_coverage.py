"""Regla de cobertura de 90 días para la banca: AIS solo cubre la ventana PSD2.

Enable Banking ofrece como máximo 90 días de historial tras la ventana inicial de
consentimiento. Cuando no hay movimientos bancarios o el último ``booking_date``
tiene más de 90 días de antigüedad, existe un hueco que AIS no puede cubrir: la
sincronización por AIS queda bloqueada y se pide un extracto CSV/XLSX actualizado.
La importación de extractos no se bloquea nunca: sigue disponible para cerrar el
hueco en cualquier momento.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.models import BankTransaction
from crypto_manager.operations.errors import DomainError

AIS_COVERAGE_DAYS = 90
AIS_GAP_CODE = "BANCA_HUECO_90_DIAS"


def coverage_status(session: Session, *, today: date | None = None) -> dict[str, Any]:
    """Calcula la cobertura del historial bancario respecto a hoy.

    Devuelve ``requires_csv`` (True si hay hueco >90 días o no hay movimientos),
    ``ais_allowed`` (su negación), la fecha de corte y el último ``booking_date``
    registrado. Con ``today`` se fija la fecha de referencia para pruebas.
    """
    reference = today or date.today()
    cutoff = reference - timedelta(days=AIS_COVERAGE_DAYS)
    last_booking = session.scalar(select(func.max(BankTransaction.booking_date)))
    count = int(session.scalar(select(func.count(BankTransaction.id))) or 0)
    gap_days = None if last_booking is None else (reference - last_booking).days
    requires_csv = last_booking is None or last_booking < cutoff

    if last_booking is None:
        message = (
            "No hay movimientos bancarios registrados: importa un extracto CSV/XLSX "
            "actualizado antes de usar la conexión AIS (cobertura máxima de 90 días)."
        )
    elif requires_csv:
        message = (
            f"El último movimiento bancario es del {last_booking.isoformat()} "
            f"({gap_days} días sin actualizar, más de {AIS_COVERAGE_DAYS} días): "
            "importa un extracto CSV/XLSX actualizado antes de sincronizar por AIS."
        )
    else:
        message = (
            f"Historial bancario al día hasta el {last_booking.isoformat()}: "
            "la sincronización AIS está disponible dentro de la ventana de 90 días."
        )

    return {
        "as_of": reference,
        "cutoff": cutoff,
        "max_ais_days": AIS_COVERAGE_DAYS,
        "transaction_count": count,
        "last_booking_date": last_booking,
        "gap_days": gap_days,
        "requires_csv": requires_csv,
        "ais_allowed": not requires_csv,
        "csv_import_allowed": True,
        "message": message,
    }


def require_ais_allowed(session: Session, *, today: date | None = None) -> dict[str, Any]:
    """Bloquea la sincronización AIS cuando hay hueco >90 días o sin movimientos."""
    status = coverage_status(session, today=today)
    if not status["ais_allowed"]:
        raise DomainError(status["message"], code=AIS_GAP_CODE)
    return status
