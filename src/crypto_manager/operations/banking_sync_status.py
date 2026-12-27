"""Fecha de la última sincronización AIS correcta, solo como aviso informativo.

La información no bloquea ninguna operación. Solo cuentan las sincronizaciones
bancarias de Enable Banking con estado ``success``; las filas de importación CSV
históricas de ``sync_history`` no entran. Devuelve solo fecha, origen y días: no
incluye contrapartes, importes ni IBAN.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import SyncHistory
from crypto_manager.models.types import as_utc, to_madrid

_AIS_PROVIDER = "enable_banking"
_NO_SYNC_MESSAGE = "Todavía no hay ninguna sincronización AIS correcta."


def _last_successful_ais_sync(session: Session) -> datetime | None:
    """Devuelve ``finished_at`` (en UTC) de la sincronización AIS correcta más reciente."""
    finished = session.scalar(
        select(SyncHistory.finished_at)
        .where(
            SyncHistory.source_type == "bank",
            SyncHistory.provider == _AIS_PROVIDER,
            SyncHistory.status == "success",
            SyncHistory.finished_at.is_not(None),
        )
        .order_by(SyncHistory.finished_at.desc(), SyncHistory.id.desc())
        .limit(1)
    )
    return as_utc(finished) if finished is not None else None


def last_sync_status(session: Session, *, today: date | None = None) -> dict[str, Any]:
    """Devuelve la fecha de la última sincronización AIS correcta respecto a hoy.

    ``last_sync_date`` se calcula en Europe/Madrid. Si no hay ninguna, ``last_sync_date``,
    ``days_since`` y ``source`` son ``None`` y el mensaje lo indica sin lanzar errores.
    Con ``today`` se fija la fecha de referencia para pruebas. No escribe en la base de
    datos ni llama a la red.
    """
    reference = today or to_madrid(datetime.now(UTC)).date()
    last_sync_at = _last_successful_ais_sync(session)
    if last_sync_at is None:
        return {
            "as_of": reference,
            "last_sync_at": None,
            "last_sync_date": None,
            "source": None,
            "days_since": None,
            "message": _NO_SYNC_MESSAGE,
        }
    last_sync_date = to_madrid(last_sync_at).date()
    return {
        "as_of": reference,
        "last_sync_at": last_sync_at,
        "last_sync_date": last_sync_date,
        "source": "ais",
        "days_since": (reference - last_sync_date).days,
        "message": f"Última actualización: {last_sync_date.isoformat()}.",
    }
