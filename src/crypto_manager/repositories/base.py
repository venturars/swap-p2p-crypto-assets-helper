"""Helpers genéricos de consulta con filtros básicos."""

from __future__ import annotations

from typing import Any, TypeVar

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

T = TypeVar("T")


def get_by_id(session: Session, model: type[T], entity_id: Any) -> T | None:
    """Devuelve una entidad por clave primaria o None."""
    return session.get(model, entity_id)


def list_all(
    session: Session,
    model: type[T],
    *,
    limit: int = 100,
    offset: int = 0,
    order_by: Any = None,
    **filters: Any,
) -> list[T]:
    """Lista entidades con filtros de igualdad (se ignoran valores None)."""
    stmt: Select[tuple[T]] = select(model)
    for column, value in filters.items():
        if value is not None:
            stmt = stmt.where(getattr(model, column) == value)
    if order_by is not None:
        stmt = stmt.order_by(order_by)
    if offset:
        stmt = stmt.offset(offset)
    return list(session.scalars(stmt.limit(limit)).all())
