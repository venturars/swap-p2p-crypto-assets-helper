"""Helpers genéricos de consulta con filtros básicos."""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session


def escape_like(text: str) -> str:
    """Escapa `%`, `_` y `\\` para búsquedas literales con LIKE/ILIKE."""
    return re.sub(r"([\\%_])", r"\\\1", text)


def get_by_id[T](session: Session, model: type[T], entity_id: Any) -> T | None:
    """Devuelve una entidad por clave primaria o None."""
    return session.get(model, entity_id)


def list_all[T](
    session: Session,
    model: type[T],
    *,
    limit: int = 100,
    offset: int = 0,
    order_by: Any = None,
    **filters: Any,
) -> list[T]:
    """Lista entidades con filtros de igualdad (se ignoran valores None)."""
    stmt = select(model)
    for column, value in filters.items():
        if value is not None:
            stmt = stmt.where(getattr(model, column) == value)
    if order_by is not None:
        stmt = stmt.order_by(order_by)
    if offset:
        stmt = stmt.offset(offset)
    return list(session.scalars(stmt.limit(limit)).all())
