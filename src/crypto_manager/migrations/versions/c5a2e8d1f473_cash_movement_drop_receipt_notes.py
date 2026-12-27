"""Retira recibo y notas de los movimientos de efectivo

Revision ID: c5a2e8d1f473
Revises: b1d9f4e6a720
Create Date: 2026-12-27

Quita de ``cash_movements`` las columnas ``receipt_number`` y ``notes`` (RNF-10 revisado).

Además, en los asientos de ``audit_log`` con ``entity_type = 'cash_movement'`` quita las
claves ``receipt_number`` y ``notes`` de ``before_json`` y ``after_json`` (RNF-18); las demás
claves no cambian. Es la única excepción a la regla de que la auditoría no se borra, y
solo la hace esta migración. Después añade un asiento de limpieza, sin valores, con
``entity_id = 'schema'``, que nombra las claves retiradas y cuenta los asientos tratados.

Todo ocurre en la misma transacción: si algo falla, no queda ninguna columna retirada ni
ningún asiento tocado a medias (CB-13). La bajada recrea las dos columnas vacías y no
recupera los valores ni las claves de auditoría (CB-11).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

from crypto_manager.models.types import dumps_json, iso_utc

revision: str = "c5a2e8d1f473"
down_revision: str | None = "b1d9f4e6a720"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CLAVES_RETIRADAS = ("receipt_number", "notes")
ENTIDAD_ASIENTO = "schema"
ACCION_ASIENTO = "purge_keys"
ACTOR_ASIENTO = "migration"
MOTIVO_ASIENTO = "Retirada de columnas; decisión del titular"


def _sin_claves(valor: Any) -> tuple[Any, bool]:
    """Devuelve el JSON sin las claves retiradas y si hubo cambio."""
    if valor is None:
        return None, False
    datos = json.loads(valor) if isinstance(valor, str) else valor
    if not isinstance(datos, dict) or not any(clave in datos for clave in CLAVES_RETIRADAS):
        return valor, False
    limpio = {clave: dato for clave, dato in datos.items() if clave not in CLAVES_RETIRADAS}
    return dumps_json(limpio), True


def _limpiar_auditoria(bind: sa.Connection) -> int:
    """Quita las claves retiradas de los asientos de efectivo y cuenta los tratados."""
    filas = (
        bind.execute(
            sa.text(
                "SELECT id, before_json, after_json FROM audit_log"
                " WHERE entity_type = 'cash_movement'"
            )
        )
        .mappings()
        .all()
    )
    tratados = 0
    for fila in filas:
        before, cambio_before = _sin_claves(fila["before_json"])
        after, cambio_after = _sin_claves(fila["after_json"])
        if not (cambio_before or cambio_after):
            continue
        bind.execute(
            sa.text(
                "UPDATE audit_log SET before_json = :before, after_json = :after WHERE id = :id"
            ),
            {"before": before, "after": after, "id": fila["id"]},
        )
        tratados += 1
    return tratados


def upgrade() -> None:
    bind = op.get_bind()
    tratados = _limpiar_auditoria(bind)
    with op.batch_alter_table("cash_movements") as batch:
        batch.drop_column("receipt_number")
        batch.drop_column("notes")
    despues = dumps_json({"campos": list(CLAVES_RETIRADAS), "asientos_tratados": tratados})
    bind.execute(
        sa.text(
            "INSERT INTO audit_log (entity_type, entity_id, action, actor, before_json,"
            " after_json, reason, created_at)"
            " VALUES ('cash_movement', :entidad, :accion, :actor, NULL, :despues, :motivo,"
            " :creado)"
        ),
        {
            "entidad": ENTIDAD_ASIENTO,
            "accion": ACCION_ASIENTO,
            "actor": ACTOR_ASIENTO,
            "despues": despues,
            "motivo": MOTIVO_ASIENTO,
            "creado": iso_utc(datetime.now(UTC)),
        },
    )


def downgrade() -> None:
    with op.batch_alter_table("cash_movements") as batch:
        batch.add_column(sa.Column("receipt_number", sa.String(128), nullable=True))
        batch.add_column(sa.Column("notes", sa.Text(), nullable=True))
