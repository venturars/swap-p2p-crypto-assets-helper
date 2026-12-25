"""Rename Token.is_native_usdc to the generic is_native_issuance

Revision ID: c2f8a10b4e71
Revises: b7c4e91a2d05
Create Date: 2026-12-25

"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op


revision: str = "c2f8a10b4e71"
down_revision: Union[str, None] = "b7c4e91a2d05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("tokens") as batch:
        batch.alter_column("is_native_usdc", new_column_name="is_native_issuance")


def downgrade() -> None:
    with op.batch_alter_table("tokens") as batch:
        batch.alter_column("is_native_issuance", new_column_name="is_native_usdc")
