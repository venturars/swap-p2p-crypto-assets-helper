"""Add per-operation commission percentage override

Revision ID: d4e7b91c3a20
Revises: c2f8a10b4e71
Create Date: 2026-12-25

"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d4e7b91c3a20"
down_revision: Union[str, None] = "c2f8a10b4e71"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("operations") as batch:
        batch.add_column(sa.Column("commission_pct", sa.Numeric(10, 6), nullable=True))
        batch.create_check_constraint(
            "commission_pct_range",
            "commission_pct IS NULL OR (commission_pct >= 0 AND commission_pct < 1)",
        )


def downgrade() -> None:
    with op.batch_alter_table("operations") as batch:
        batch.drop_constraint("commission_pct_range", type_="check")
        batch.drop_column("commission_pct")
