"""Enlaces de transferencia con movimientos de entrada y salida

Revision ID: e2b7d4a9c318
Revises: c5a2e8d1f473
Create Date: 2026-12-28

Crea ``transfer_links`` (enlace de dos movimientos: propia o P2P, con modo y valor de comisión) y
``transfer_link_legs`` (un movimiento por lado, sobre un único movimiento de banco, efectivo o
blockchain, con su importe enlazado y su valoración en EUR). No cambia datos existentes.

La bajada elimina las dos tablas en orden inverso.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

from crypto_manager.models.types import ExactDecimal, UTCDateTime

revision: str = "e2b7d4a9c318"
down_revision: Union[str, None] = "c5a2e8d1f473"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "transfer_links",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("link_kind", sa.String(length=16), nullable=False),
        sa.Column("counterparty_id", sa.Integer(), nullable=True),
        sa.Column("link_date", sa.Date(), nullable=False),
        sa.Column("fee_mode", sa.String(length=16), nullable=False),
        sa.Column("fee_value", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("fee_eur", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("deactivated_at", UTCDateTime(length=40), nullable=True),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.Column("updated_at", UTCDateTime(length=40), nullable=False),
        sa.CheckConstraint(
            "link_kind IN ('own_transfer', 'p2p')",
            name=op.f("ck_transfer_links_link_kind_valid"),
        ),
        sa.CheckConstraint(
            "fee_mode IN ('fixed_eur', 'pct_outgoing')",
            name=op.f("ck_transfer_links_fee_mode_valid"),
        ),
        sa.CheckConstraint("fee_value >= 0", name=op.f("ck_transfer_links_fee_value_non_negative")),
        sa.CheckConstraint(
            "fee_mode <> 'pct_outgoing' OR fee_value < 1",
            name=op.f("ck_transfer_links_fee_pct_range"),
        ),
        sa.CheckConstraint(
            "fee_eur IS NULL OR fee_eur >= 0",
            name=op.f("ck_transfer_links_fee_eur_non_negative"),
        ),
        sa.CheckConstraint(
            "(link_kind = 'own_transfer' AND counterparty_id IS NULL)"
            " OR (link_kind = 'p2p' AND counterparty_id IS NOT NULL)",
            name=op.f("ck_transfer_links_counterparty_by_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["counterparty_id"],
            ["counterparties.id"],
            name=op.f("fk_transfer_links_counterparty_id_counterparties"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transfer_links")),
    )
    op.create_index("ix_transfer_links_link_date", "transfer_links", ["link_date"], unique=False)
    op.create_index("ix_transfer_links_is_active", "transfer_links", ["is_active"], unique=False)

    op.create_table(
        "transfer_link_legs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("link_id", sa.Integer(), nullable=False),
        sa.Column("side", sa.String(length=8), nullable=False),
        sa.Column("bank_transaction_id", sa.Integer(), nullable=True),
        sa.Column("cash_movement_id", sa.Integer(), nullable=True),
        sa.Column("blockchain_transaction_id", sa.Integer(), nullable=True),
        sa.Column("asset_code", sa.String(length=32), nullable=False),
        sa.Column("amount_linked", ExactDecimal(length=64), nullable=False),
        sa.Column("valuation_status", sa.String(length=16), nullable=False),
        sa.Column("eur_value", sa.Numeric(precision=20, scale=2), nullable=True),
        sa.Column("usd_price", sa.Numeric(precision=20, scale=10), nullable=True),
        sa.Column("fx_rate_eur_usd", sa.Numeric(precision=20, scale=10), nullable=True),
        sa.Column("fx_rate_date", sa.Date(), nullable=True),
        sa.Column("fx_source", sa.String(length=32), nullable=True),
        sa.Column("fx_provider", sa.String(length=64), nullable=True),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.CheckConstraint(
            "side IN ('incoming', 'outgoing')",
            name=op.f("ck_transfer_link_legs_side_valid"),
        ),
        sa.CheckConstraint(
            "valuation_status IN ('ok', 'pending')",
            name=op.f("ck_transfer_link_legs_valuation_status_valid"),
        ),
        sa.CheckConstraint(
            "valuation_status = 'pending' OR eur_value IS NOT NULL",
            name=op.f("ck_transfer_link_legs_ok_has_eur_value"),
        ),
        sa.CheckConstraint(
            "CASE WHEN bank_transaction_id IS NULL THEN 0 ELSE 1 END"
            " + CASE WHEN cash_movement_id IS NULL THEN 0 ELSE 1 END"
            " + CASE WHEN blockchain_transaction_id IS NULL THEN 0 ELSE 1 END = 1",
            name=op.f("ck_transfer_link_legs_one_source"),
        ),
        sa.CheckConstraint(
            "fx_rate_eur_usd IS NULL OR fx_rate_eur_usd > 0",
            name=op.f("ck_transfer_link_legs_fx_rate_positive"),
        ),
        sa.CheckConstraint(
            "usd_price IS NULL OR usd_price > 0",
            name=op.f("ck_transfer_link_legs_usd_price_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["link_id"],
            ["transfer_links.id"],
            name=op.f("fk_transfer_link_legs_link_id_transfer_links"),
        ),
        sa.ForeignKeyConstraint(
            ["bank_transaction_id"],
            ["bank_transactions.id"],
            name=op.f("fk_transfer_link_legs_bank_transaction_id_bank_transactions"),
        ),
        sa.ForeignKeyConstraint(
            ["cash_movement_id"],
            ["cash_movements.id"],
            name=op.f("fk_transfer_link_legs_cash_movement_id_cash_movements"),
        ),
        sa.ForeignKeyConstraint(
            ["blockchain_transaction_id"],
            ["blockchain_transactions.id"],
            name=op.f("fk_transfer_link_legs_blockchain_transaction_id_blockchain_transactions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transfer_link_legs")),
        sa.UniqueConstraint("link_id", "side", name="uq_transfer_link_legs_link_side"),
    )


def downgrade() -> None:
    op.drop_table("transfer_link_legs")
    op.drop_index("ix_transfer_links_is_active", table_name="transfer_links")
    op.drop_index("ix_transfer_links_link_date", table_name="transfer_links")
    op.drop_table("transfer_links")
