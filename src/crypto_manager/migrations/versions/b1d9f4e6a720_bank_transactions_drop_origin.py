"""Retira el origen de los movimientos bancarios

Revision ID: b1d9f4e6a720
Revises: e7c4b2a9d310
Create Date: 2026-12-27

Quita de ``bank_transactions`` las columnas ``provider``, ``provider_tx_id``,
``source_file`` y ``source_format``, y el índice único ``(account_id, provider_tx_id)``.
La deduplicación sigue en ``uq_bank_transactions_fingerprint``. La bajada recrea las
columnas y el índice, pero los valores borrados no se recuperan: ``provider`` queda
como ``desconocido``.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b1d9f4e6a720"
down_revision: str | None = "e7c4b2a9d310"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_bank_transactions_account_provider_tx", table_name="bank_transactions")
    with op.batch_alter_table("bank_transactions") as batch:
        batch.drop_column("provider")
        batch.drop_column("provider_tx_id")
        batch.drop_column("source_file")
        batch.drop_column("source_format")


def downgrade() -> None:
    with op.batch_alter_table("bank_transactions") as batch:
        batch.add_column(sa.Column("provider", sa.String(64), nullable=True))
        batch.add_column(sa.Column("provider_tx_id", sa.String(128), nullable=True))
        batch.add_column(sa.Column("source_file", sa.String(255), nullable=True))
        batch.add_column(sa.Column("source_format", sa.String(16), nullable=True))
    op.execute("UPDATE bank_transactions SET provider = 'desconocido' WHERE provider IS NULL")
    with op.batch_alter_table("bank_transactions") as batch:
        batch.alter_column("provider", existing_type=sa.String(64), nullable=False)
    op.create_index(
        "uq_bank_transactions_account_provider_tx",
        "bank_transactions",
        ["account_id", "provider_tx_id"],
        unique=True,
    )
