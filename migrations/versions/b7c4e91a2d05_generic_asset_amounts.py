"""Generic asset amounts and multi-asset schema

Revision ID: b7c4e91a2d05
Revises: 238fe829d9b3
Create Date: 2026-12-25

"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "b7c4e91a2d05"
down_revision: Union[str, None] = "238fe829d9b3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # El activo económico es genérico; la condición de emisión nativa vive en tokens.
    with op.batch_alter_table("assets") as batch:
        batch.drop_column("is_native_usdc")

    with op.batch_alter_table("operations") as batch:
        batch.alter_column("usdc_amount", new_column_name="crypto_amount", type_=sa.String(64))
        batch.alter_column("fee_usdc", new_column_name="fee_crypto", type_=sa.String(64))
        batch.drop_constraint("usdc_amount_non_negative", type_="check")
        batch.drop_constraint("fee_usdc_non_negative", type_="check")
        batch.create_check_constraint(
            "crypto_amount_non_negative", "crypto_amount IS NULL OR crypto_amount >= 0"
        )
        batch.create_check_constraint(
            "fee_crypto_non_negative", "fee_crypto IS NULL OR fee_crypto >= 0"
        )
        batch.add_column(sa.Column("asset_id", sa.Integer, sa.ForeignKey("assets.id"), nullable=True))

    with op.batch_alter_table("wallets") as batch:
        batch.drop_constraint("network_valid", type_="check")
        batch.create_check_constraint("chain_id_positive", "chain_id > 0")

    with op.batch_alter_table("blockchain_transactions") as batch:
        batch.alter_column("amount_usdc", new_column_name="amount", type_=sa.String(64))
        batch.drop_constraint("amount_non_negative", type_="check")
        batch.create_check_constraint("amount_non_negative", "amount >= 0")
        batch.add_column(sa.Column("asset_id", sa.Integer, sa.ForeignKey("assets.id"), nullable=True))

    op.execute(
        """
        UPDATE blockchain_transactions
        SET asset_id = (
            SELECT tokens.asset_id FROM tokens WHERE tokens.id = blockchain_transactions.token_id
        )
        WHERE asset_id IS NULL
        """
    )
    with op.batch_alter_table("blockchain_transactions") as batch:
        batch.alter_column("asset_id", nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("blockchain_transactions") as batch:
        batch.drop_column("asset_id")
        batch.drop_constraint("amount_non_negative", type_="check")
        batch.alter_column("amount", new_column_name="amount_usdc", type_=sa.String(64))
        batch.create_check_constraint(
            "amount_non_negative", "amount_usdc >= 0"
        )

    with op.batch_alter_table("wallets") as batch:
        batch.drop_constraint("chain_id_positive", type_="check")
        batch.create_check_constraint("network_valid", "network IN ('base', 'polygon')")

    with op.batch_alter_table("operations") as batch:
        batch.drop_column("asset_id")
        batch.drop_constraint("fee_crypto_non_negative", type_="check")
        batch.drop_constraint("crypto_amount_non_negative", type_="check")
        batch.alter_column("fee_crypto", new_column_name="fee_usdc", type_=sa.String(64))
        batch.alter_column("crypto_amount", new_column_name="usdc_amount", type_=sa.String(64))
        batch.create_check_constraint(
            "fee_usdc_non_negative", "fee_usdc IS NULL OR fee_usdc >= 0"
        )
        batch.create_check_constraint(
            "usdc_amount_non_negative", "usdc_amount IS NULL OR usdc_amount >= 0"
        )

    with op.batch_alter_table("assets") as batch:
        batch.add_column(sa.Column("is_native_usdc", sa.Boolean(), nullable=False, server_default=sa.false()))
