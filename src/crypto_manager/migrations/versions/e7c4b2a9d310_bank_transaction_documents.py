"""Adjuntos de documentos a transacciones bancarias

Revision ID: e7c4b2a9d310
Revises: a9d3e6f1c825
Create Date: 2026-12-27

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7c4b2a9d310"
down_revision: str | None = "a9d3e6f1c825"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("documents") as batch:
        batch.add_column(
            sa.Column("bank_transaction_id", sa.Integer, sa.ForeignKey("bank_transactions.id"), nullable=True)
        )
    op.create_index("ix_documents_bank_transaction_id", "documents", ["bank_transaction_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_documents_bank_transaction_id", table_name="documents")
    with op.batch_alter_table("documents") as batch:
        batch.drop_column("bank_transaction_id")
