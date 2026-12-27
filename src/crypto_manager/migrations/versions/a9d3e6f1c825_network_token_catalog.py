"""Network and token catalog: catalog_networks and catalog_tokens, seeded from f3a8c1d5e902

Revision ID: a9d3e6f1c825
Revises: f3a8c1d5e902
Create Date: 2026-12-27

"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

import sqlalchemy as sa
from alembic import op

from crypto_manager.models.types import UTCDateTime, utcnow

revision: str = "a9d3e6f1c825"
down_revision: str | None = "f3a8c1d5e902"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Datos literales de la migración f3a8c1d5e902 (VERIFIED_USDC) y de la configuración de redes
# en ese momento. Así la migración no depende de las constantes de la aplicación.
SEED_NETWORKS: list[dict[str, object]] = [
    {
        "chain_id": 8453,
        "name": "base",
        "explorer_url": "https://basescan.org",
        "rpc_url": "https://mainnet.base.org",
        "sync_start_date": date(2026, 1, 1),
        "activo": True,
    },
    {
        "chain_id": 137,
        "name": "polygon",
        "explorer_url": "https://polygonscan.com",
        "rpc_url": "https://polygon.drpc.org",
        "sync_start_date": date(2026, 1, 1),
        "activo": True,
    },
]
SEED_TOKENS: list[dict[str, object]] = [
    {
        "chain_id": 8453,
        "contract_address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "symbol": "USDC",
        "decimals": 6,
        "asset_code": "USDC_BASE",
        "activo": True,
    },
    {
        "chain_id": 137,
        "contract_address": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "symbol": "USDC",
        "decimals": 6,
        "asset_code": "USDC_POLYGON",
        "activo": True,
    },
]


def upgrade() -> None:
    op.create_table(
        "catalog_networks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("explorer_url", sa.String(length=255), nullable=False),
        sa.Column("rpc_url", sa.String(length=500), nullable=False),
        sa.Column("sync_start_date", sa.Date(), nullable=True),
        sa.Column("activo", sa.Boolean(), nullable=False),
        sa.Column("updated_at", UTCDateTime(length=40), nullable=False),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.CheckConstraint("chain_id > 0", name=op.f("ck_catalog_networks_chain_id_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_networks")),
        sa.UniqueConstraint("chain_id", name="uq_catalog_networks_chain_id"),
        sa.UniqueConstraint("name", name="uq_catalog_networks_name"),
    )
    op.create_table(
        "catalog_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False),
        sa.Column("contract_address", sa.String(length=42), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("decimals", sa.Integer(), nullable=False),
        sa.Column("asset_code", sa.String(length=32), nullable=False),
        sa.Column("activo", sa.Boolean(), nullable=False),
        sa.Column("updated_at", UTCDateTime(length=40), nullable=False),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.CheckConstraint("chain_id > 0", name=op.f("ck_catalog_tokens_chain_id_positive")),
        sa.CheckConstraint("decimals >= 0", name=op.f("ck_catalog_tokens_decimals_non_negative")),
        sa.ForeignKeyConstraint(
            ["chain_id"],
            ["catalog_networks.chain_id"],
            name=op.f("fk_catalog_tokens_chain_id_catalog_networks"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_catalog_tokens")),
        sa.UniqueConstraint(
            "chain_id", "contract_address", name="uq_catalog_tokens_chain_contract"
        ),
        sa.UniqueConstraint("asset_code", name="uq_catalog_tokens_asset_code"),
    )
    op.create_index(
        op.f("ix_catalog_tokens_chain_id"), "catalog_tokens", ["chain_id"], unique=False
    )

    now = utcnow()
    networks = sa.table(
        "catalog_networks",
        sa.column("chain_id", sa.Integer),
        sa.column("name", sa.String),
        sa.column("explorer_url", sa.String),
        sa.column("rpc_url", sa.String),
        sa.column("sync_start_date", sa.Date),
        sa.column("activo", sa.Boolean),
        sa.column("updated_at", UTCDateTime(length=40)),
        sa.column("created_at", UTCDateTime(length=40)),
    )
    tokens = sa.table(
        "catalog_tokens",
        sa.column("chain_id", sa.Integer),
        sa.column("contract_address", sa.String),
        sa.column("symbol", sa.String),
        sa.column("decimals", sa.Integer),
        sa.column("asset_code", sa.String),
        sa.column("activo", sa.Boolean),
        sa.column("updated_at", UTCDateTime(length=40)),
        sa.column("created_at", UTCDateTime(length=40)),
    )
    op.bulk_insert(
        networks, [{**row, "created_at": now, "updated_at": now} for row in SEED_NETWORKS]
    )
    op.bulk_insert(tokens, [{**row, "created_at": now, "updated_at": now} for row in SEED_TOKENS])


def downgrade() -> None:
    op.drop_index(op.f("ix_catalog_tokens_chain_id"), table_name="catalog_tokens")
    op.drop_table("catalog_tokens")
    op.drop_table("catalog_networks")
