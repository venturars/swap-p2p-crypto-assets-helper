"""Bloqueo RGPD genérico y enmascarado de claves RPC en auditoría.

Revision ID: a7e1c3d9b502
Revises: f4c9b7a2e815

Crea ``retention_blocks`` para bloquear filas de cualquier tabla con datos personales sin alterar
todas las tablas, y enmascara las URL de RPC guardadas en asientos ``catalog_network`` de
``audit_log``, única excepción acotada a la regla de no borrar auditoría (igual que c5a2e8d1f473).
La bajada elimina la tabla; no recupera las claves ya enmascaradas.
"""

from __future__ import annotations

from collections.abc import Sequence
from json import dumps, loads
from urllib.parse import urlsplit

import sqlalchemy as sa
from alembic import op

from crypto_manager.models.types import UTCDateTime

revision: str = "a7e1c3d9b502"
down_revision: str | None = "f4c9b7a2e815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _mask_url(value: object) -> object:
    if not isinstance(value, str):
        return value
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return value
    base = f"{parts.scheme}://{parts.netloc}"
    return f"{base}/…" if parts.path or parts.query else base


def _mask_audit_rpc() -> int:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, before_json, after_json FROM audit_log WHERE entity_type = 'catalog_network'"
            " AND (before_json IS NOT NULL OR after_json IS NOT NULL)"
        )
    ).all()
    changed = 0
    for row_id, before_json, after_json in rows:
        updated = False
        new_before, new_after = before_json, after_json
        for label, payload in (("before", before_json), ("after", after_json)):
            if not payload:
                continue
            data = loads(payload) if isinstance(payload, str) else payload
            if isinstance(data, dict) and "rpc_url" in data:
                masked = _mask_url(data["rpc_url"])
                if masked != data["rpc_url"]:
                    data["rpc_url"] = masked
                    if label == "before":
                        new_before = dumps(data, ensure_ascii=False, sort_keys=True)
                    else:
                        new_after = dumps(data, ensure_ascii=False, sort_keys=True)
                    updated = True
        if updated:
            conn.execute(
                sa.text("UPDATE audit_log SET before_json = :b, after_json = :a WHERE id = :id"),
                {"b": new_before, "a": new_after, "id": row_id},
            )
            changed += 1
    return changed


def upgrade() -> None:
    op.create_table(
        "retention_blocks",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.String(length=128), nullable=False),
        sa.Column("blocked_until", UTCDateTime(length=40), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.Column("updated_at", UTCDateTime(length=40), nullable=False),
        sa.UniqueConstraint("entity_type", "entity_id", name="uq_retention_blocks_entity"),
    )
    op.create_index("ix_retention_blocks_blocked_until", "retention_blocks", ["blocked_until"])

    changed = _mask_audit_rpc()
    if changed:
        op.get_bind().execute(
            sa.text(
                "INSERT INTO audit_log (entity_type, entity_id, action, actor,"
                " before_json, after_json, created_at)"
                " VALUES ('retention', 'audit_log', 'mask_rpc_urls', 'local_user', NULL,"
                " '{\"asientos_tratados\": ' || :n || '}',"
                " '2027-01-01T00:00:00.000000Z')"
            ),
            {"n": changed},
        )


def downgrade() -> None:
    op.drop_index("ix_retention_blocks_blocked_until", table_name="retention_blocks")
    op.drop_table("retention_blocks")
