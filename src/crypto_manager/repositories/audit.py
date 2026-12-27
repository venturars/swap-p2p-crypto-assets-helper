"""Escritura de entradas de auditoría para toda corrección o reclasificación."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from crypto_manager.models import AuditLog
from crypto_manager.models.types import dumps_json


def _json_safe(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    return json.loads(dumps_json(value))


def record_audit(
    session: Session,
    entity_type: str,
    entity_id: str | int,
    action: str,
    before: Any,
    after: Any,
    reason: str = "",
    actor: str = "local_user",
) -> AuditLog:
    """Registra before/after serializados; no muta ni elimina registros previos.

    La única excepción es la limpieza puntual de las claves ``receipt_number`` y ``notes`` de
    los asientos de ``cash_movement`` (RNF-18), que hace la migración ``c5a2e8d1f473`` con SQL
    directo dentro de su transacción. Esta función no la hace ni cambia de comportamiento.
    """
    entry = AuditLog(
        entity_type=entity_type,
        entity_id=str(entity_id),
        action=action,
        actor=actor,
        before_json=_json_safe(before),
        after_json=_json_safe(after),
        reason=reason or None,
    )
    session.add(entry)
    return entry
