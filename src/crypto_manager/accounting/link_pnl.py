"""Resultado operativo de los enlaces por periodo (caja, no cálculo fiscal FIFO).

Agrupa los enlaces activos por su fecha local (Europe/Madrid) en día, semana ISO, mes o año.
El beneficio de un enlace es entrada EUR menos salida EUR. Todo enlace activo está valorado (RF-45),
así que el periodo no tiene estado pendiente (RF-48). Solo lee la base local.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import TransferLink
from crypto_manager.operations.errors import DomainError

Period = Literal["day", "week", "month", "year"]
PERIODS: tuple[Period, ...] = ("day", "week", "month", "year")
_CENT = Decimal("0.01")


def period_key(day: date, period: Period) -> str:
    """Clave del periodo: AAAA-MM-DD, AAAA-Www (semana ISO), AAAA-MM o AAAA."""
    if period == "day":
        return day.isoformat()
    if period == "week":
        iso = day.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    if period == "month":
        return f"{day.year:04d}-{day.month:02d}"
    if period == "year":
        return f"{day.year:04d}"
    raise DomainError("Periodo no reconocido", code="PERIODO_NO_VALIDO")


def _empty_bucket(key: str) -> dict[str, Any]:
    return {
        "key": key,
        "eur_in": Decimal("0.00"),
        "eur_out": Decimal("0.00"),
        "profit_eur": Decimal("0.00"),
        "links": 0,
    }


def _add(target: dict[str, Any], source: dict[str, Any]) -> None:
    for field in ("eur_in", "eur_out", "profit_eur", "links"):
        target[field] += source[field]


def _link_figures(link: TransferLink) -> dict[str, Decimal]:
    """Importes de un enlace activo a céntimos: entrada, salida y beneficio."""
    by_side = {leg.side: leg for leg in link.legs}
    incoming = by_side.get("incoming")
    outgoing = by_side.get("outgoing")
    if incoming is None or outgoing is None:
        raise DomainError(
            f"El enlace {link.id} no tiene los dos movimientos", code="ENLACE_INCOMPLETO"
        )
    eur_in = Decimal(incoming.eur_value)
    eur_out = Decimal(outgoing.eur_value)
    return {
        "eur_in": eur_in,
        "eur_out": eur_out,
        "profit_eur": (eur_in - eur_out).quantize(_CENT),
    }


def aggregate_profit(
    session: Session,
    period: Period,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, Any]:
    """Agrega los enlaces activos por periodo y devuelve ``buckets`` ordenados y ``totals``."""
    if period not in PERIODS:
        raise DomainError("El periodo debe ser day, week, month o year", code="PERIODO_NO_VALIDO")
    if date_from is not None and date_to is not None and date_from > date_to:
        raise DomainError("El rango de fechas está invertido", code="RANGO_NO_VALIDO")

    query = select(TransferLink).where(TransferLink.is_active.is_(True))
    if date_from is not None:
        query = query.where(TransferLink.link_date >= date_from)
    if date_to is not None:
        query = query.where(TransferLink.link_date <= date_to)
    links = session.scalars(query.order_by(TransferLink.link_date, TransferLink.id)).all()

    buckets: dict[str, dict[str, Any]] = {}
    totals = _empty_bucket("total")
    for link in links:
        key = period_key(link.link_date, period)
        bucket = buckets.setdefault(key, _empty_bucket(key))
        figures = _link_figures(link)
        for field, value in figures.items():
            bucket[field] += value
        bucket["links"] += 1
        _add(totals, {**figures, "links": 1})

    return {
        "period": period,
        "buckets": [buckets[key] for key in sorted(buckets)],
        "totals": totals,
    }


__all__ = ["PERIODS", "Period", "aggregate_profit", "period_key"]
