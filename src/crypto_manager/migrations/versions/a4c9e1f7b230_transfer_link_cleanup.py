"""Limpia los enlaces: nota del enlace y retirada de tipo, contraparte, comisión e importes

Revision ID: a4c9e1f7b230
Revises: e2b7d4a9c318
Create Date: 2026-12-28

En ``transfer_links`` añade ``notes`` (vacía en las filas existentes) y retira ``link_kind``,
``counterparty_id``, ``fee_mode``, ``fee_value`` y ``fee_eur``, con sus restricciones.

En ``transfer_link_legs`` retira ``amount_linked`` y ``usd_price``, con la restricción
``usd_price_positive``. Conserva los tres FK de origen, ``side``, ``asset_code``,
``eur_value``, ``valuation_status``, ``fx_*`` y ``created_at``, para no alterar el resultado
histórico.

No borra filas ni toca ``counterparties`` ni ``audit_log``. La bajada recrea las columnas con
sus valores por defecto antiguos y no recupera los valores retirados.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from crypto_manager.models.types import ExactDecimal

revision: str = "a4c9e1f7b230"
down_revision: str | None = "e2b7d4a9c318"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("transfer_links") as batch:
        batch.add_column(sa.Column("notes", sa.Text(), nullable=False, server_default=""))
        batch.drop_constraint(op.f("ck_transfer_links_link_kind_valid"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_links_fee_mode_valid"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_links_fee_value_non_negative"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_links_fee_pct_range"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_links_fee_eur_non_negative"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_links_counterparty_by_kind"), type_="check")
        batch.drop_constraint(
            op.f("fk_transfer_links_counterparty_id_counterparties"), type_="foreignkey"
        )
        batch.drop_column("link_kind")
        batch.drop_column("counterparty_id")
        batch.drop_column("fee_mode")
        batch.drop_column("fee_value")
        batch.drop_column("fee_eur")

    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.drop_constraint(op.f("ck_transfer_link_legs_usd_price_positive"), type_="check")
        batch.drop_column("amount_linked")
        batch.drop_column("usd_price")


def downgrade() -> None:
    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.add_column(
            sa.Column("amount_linked", ExactDecimal(length=64), nullable=False, server_default="0")
        )
        batch.add_column(sa.Column("usd_price", sa.Numeric(precision=20, scale=10), nullable=True))
        batch.create_check_constraint(
            op.f("ck_transfer_link_legs_usd_price_positive"), "usd_price IS NULL OR usd_price > 0"
        )

    with op.batch_alter_table("transfer_links") as batch:
        batch.add_column(
            sa.Column(
                "link_kind", sa.String(length=16), nullable=False, server_default="own_transfer"
            )
        )
        batch.add_column(sa.Column("counterparty_id", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("fee_mode", sa.String(length=16), nullable=False, server_default="fixed_eur")
        )
        batch.add_column(
            sa.Column(
                "fee_value", sa.Numeric(precision=10, scale=6), nullable=False, server_default="0"
            )
        )
        batch.add_column(sa.Column("fee_eur", sa.Numeric(precision=20, scale=2), nullable=True))
        batch.create_foreign_key(
            op.f("fk_transfer_links_counterparty_id_counterparties"),
            "counterparties",
            ["counterparty_id"],
            ["id"],
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_link_kind_valid"), "link_kind IN ('own_transfer', 'p2p')"
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_fee_mode_valid"), "fee_mode IN ('fixed_eur', 'pct_outgoing')"
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_fee_value_non_negative"), "fee_value >= 0"
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_fee_pct_range"), "fee_mode <> 'pct_outgoing' OR fee_value < 1"
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_fee_eur_non_negative"), "fee_eur IS NULL OR fee_eur >= 0"
        )
        batch.create_check_constraint(
            op.f("ck_transfer_links_counterparty_by_kind"),
            "(link_kind = 'own_transfer' AND counterparty_id IS NULL)"
            " OR (link_kind = 'p2p' AND counterparty_id IS NOT NULL)",
        )
        batch.drop_column("notes")
