"""Consultas de bloqueo RGPD aplicables a cualquier tabla con datos personales."""

from __future__ import annotations

from sqlalchemy import ColumnElement, String, and_, cast, select
from sqlalchemy.orm import Session

from crypto_manager.models import RetentionBlock


def is_blocked(session: Session, entity_type: str, entity_id: str | int) -> bool:
    """Indica si la fila está bloqueada: no se muestra ni se lee hasta su purga explícita."""
    return (
        session.scalars(
            select(RetentionBlock.id).where(
                RetentionBlock.entity_type == entity_type,
                RetentionBlock.entity_id == str(entity_id),
            )
        ).first()
        is not None
    )


def active_filter(
    session: Session,
    entity_type: str,
    id_column: ColumnElement[object],
    own_blocked_until: ColumnElement[object] | None = None,
) -> ColumnElement[bool]:
    """Predicado SQL que excluye filas bloqueadas en `retention_blocks` o en su propia columna."""
    blocked_ids = select(cast(RetentionBlock.entity_id, String(128))).where(
        RetentionBlock.entity_type == entity_type
    )
    conditions = [cast(id_column, String(128)).not_in(blocked_ids)]
    if own_blocked_until is not None:
        conditions.append(own_blocked_until.is_(None))
    return and_(*conditions)
