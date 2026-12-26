"""Unify wallets: one wallet per address with networks and followed tokens

Revision ID: f3a8c1d5e902
Revises: d4e7b91c3a20
Create Date: 2026-12-26

"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from crypto_manager.models.types import UTCDateTime, utcnow


revision: str = "f3a8c1d5e902"
down_revision: Union[str, None] = "d4e7b91c3a20"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Copia literal de VERIFIED_CONTRACTS en el momento de migrar: (chain_id) -> datos del USDC.
# Así la migración no depende de las constantes de la aplicación, que pueden cambiar.
VERIFIED_USDC: dict[int, dict[str, str]] = {
    8453: {
        "address": "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913",
        "checksum": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "asset_code": "USDC_BASE",
        "network": "base",
    },
    137: {
        "address": "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359",
        "checksum": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "asset_code": "USDC_POLYGON",
        "network": "polygon",
    },
}
ASSET_TYPE_CRYPTO = "crypto"
USDC_DECIMALS = 6
USDC_SYMBOL = "USDC"
ALIAS_MAX = 128


def _wallet_table() -> sa.TableClause:
    return sa.table(
        "wallets",
        sa.column("id", sa.Integer),
        sa.column("address", sa.String),
        sa.column("display_address", sa.String),
        sa.column("chain_id", sa.Integer),
        sa.column("label", sa.String),
        sa.column("is_own_wallet", sa.Boolean),
        sa.column("alias", sa.String),
        sa.column("is_active", sa.Boolean),
        sa.column("updated_at", UTCDateTime(length=40)),
    )


def _merge_wallet_rows(bind: sa.engine.Connection) -> None:
    """Fusiona filas por dirección: una cartera por dirección con sus redes y transacciones."""
    now = utcnow()
    wallets = _wallet_table()
    rows = bind.execute(
        sa.select(
            wallets.c.id,
            wallets.c.address,
            wallets.c.chain_id,
            wallets.c.label,
            wallets.c.is_own_wallet,
        ).order_by(wallets.c.id)
    ).all()

    groups: dict[str, list] = defaultdict(list)
    for row in rows:
        groups[row.address.lower()].append(row)

    network_table = sa.table(
        "wallet_networks",
        sa.column("wallet_id", sa.Integer),
        sa.column("chain_id", sa.Integer),
        sa.column("created_at", UTCDateTime(length=40)),
    )
    bctx = sa.table("blockchain_transactions", sa.column("wallet_id", sa.Integer))
    history = sa.table("sync_history", sa.column("target", sa.String))

    survivors_networks: list[tuple[int, int]] = []
    for address, group in groups.items():
        survivor = group[0]
        alias = (survivor.label or "").strip()[:ALIAS_MAX] or f"Cartera {survivor.id}"
        is_active = any(bool(row.is_own_wallet) for row in group)
        bind.execute(
            wallets.update()
            .where(wallets.c.id == survivor.id)
            .values(
                address=address,
                alias=alias,
                is_active=is_active,
                updated_at=now,
            )
        )
        for row in group:
            # El destino de sync_history pasa de wallet:<id> a wallet:<cartera>:<red>.
            bind.execute(
                history.update()
                .where(history.c.target == f"wallet:{row.id}")
                .values(target=f"wallet:{survivor.id}:{row.chain_id}")
            )
            if row.id != survivor.id:
                bind.execute(
                    bctx.update().where(bctx.c.wallet_id == row.id).values(wallet_id=survivor.id)
                )
                bind.execute(wallets.delete().where(wallets.c.id == row.id))
            exists = bind.execute(
                sa.select(network_table.c.wallet_id).where(
                    network_table.c.wallet_id == survivor.id,
                    network_table.c.chain_id == row.chain_id,
                )
            ).first()
            if exists is None:
                bind.execute(
                    network_table.insert().values(
                        wallet_id=survivor.id, chain_id=row.chain_id, created_at=now
                    )
                )
            survivors_networks.append((survivor.id, row.chain_id))

    _attach_verified_usdc(bind, survivors_networks, now)


def _attach_verified_usdc(
    bind: sa.engine.Connection, pairs: list[tuple[int, int]], now: datetime
) -> None:
    """Crea el activo y el token USDC verificado de cada red y lo sigue la cartera."""
    assets = sa.table(
        "assets",
        sa.column("id", sa.Integer),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("asset_type", sa.String),
        sa.column("decimals", sa.Integer),
        sa.column("created_at", UTCDateTime(length=40)),
    )
    tokens = sa.table(
        "tokens",
        sa.column("id", sa.Integer),
        sa.column("chain_id", sa.Integer),
        sa.column("contract_address", sa.String),
        sa.column("original_address", sa.String),
        sa.column("symbol", sa.String),
        sa.column("decimals", sa.Integer),
        sa.column("asset_id", sa.Integer),
        sa.column("is_native_issuance", sa.Boolean),
        sa.column("created_at", UTCDateTime(length=40)),
    )
    wallet_tokens = sa.table(
        "wallet_tokens",
        sa.column("wallet_id", sa.Integer),
        sa.column("token_id", sa.Integer),
        sa.column("created_at", UTCDateTime(length=40)),
    )

    for wallet_id, chain_id in pairs:
        usdc = VERIFIED_USDC.get(chain_id)
        if usdc is None:
            continue
        asset_id = bind.execute(
            sa.select(assets.c.id).where(assets.c.code == usdc["asset_code"])
        ).scalar()
        if asset_id is None:
            bind.execute(
                assets.insert().values(
                    code=usdc["asset_code"],
                    name=f"{USDC_SYMBOL} {usdc['network'].capitalize()}",
                    asset_type=ASSET_TYPE_CRYPTO,
                    decimals=USDC_DECIMALS,
                    created_at=now,
                )
            )
            asset_id = bind.execute(
                sa.select(assets.c.id).where(assets.c.code == usdc["asset_code"])
            ).scalar()

        token_id = bind.execute(
            sa.select(tokens.c.id).where(
                tokens.c.chain_id == chain_id,
                tokens.c.contract_address == usdc["checksum"],
            )
        ).scalar()
        if token_id is None:
            bind.execute(
                tokens.insert().values(
                    chain_id=chain_id,
                    contract_address=usdc["checksum"],
                    original_address=usdc["checksum"],
                    symbol=USDC_SYMBOL,
                    decimals=USDC_DECIMALS,
                    asset_id=asset_id,
                    is_native_issuance=True,
                    created_at=now,
                )
            )
            token_id = bind.execute(
                sa.select(tokens.c.id).where(
                    tokens.c.chain_id == chain_id,
                    tokens.c.contract_address == usdc["checksum"],
                )
            ).scalar()

        linked = bind.execute(
            sa.select(wallet_tokens.c.wallet_id).where(
                wallet_tokens.c.wallet_id == wallet_id,
                wallet_tokens.c.token_id == token_id,
            )
        ).first()
        if linked is None:
            bind.execute(
                wallet_tokens.insert().values(
                    wallet_id=wallet_id, token_id=token_id, created_at=now
                )
            )


def upgrade() -> None:
    op.create_table(
        "wallet_networks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("wallet_id", sa.Integer(), nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.CheckConstraint("chain_id > 0", name=op.f("ck_wallet_networks_chain_id_positive")),
        sa.ForeignKeyConstraint(
            ["wallet_id"], ["wallets.id"], name=op.f("fk_wallet_networks_wallet_id_wallets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wallet_networks")),
        sa.UniqueConstraint("wallet_id", "chain_id", name="uq_wallet_networks_wallet_chain"),
    )
    op.create_table(
        "wallet_tokens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("wallet_id", sa.Integer(), nullable=False),
        sa.Column("token_id", sa.Integer(), nullable=False),
        sa.Column("created_at", UTCDateTime(length=40), nullable=False),
        sa.ForeignKeyConstraint(
            ["token_id"], ["tokens.id"], name=op.f("fk_wallet_tokens_token_id_tokens")
        ),
        sa.ForeignKeyConstraint(
            ["wallet_id"], ["wallets.id"], name=op.f("fk_wallet_tokens_wallet_id_wallets")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wallet_tokens")),
        sa.UniqueConstraint("wallet_id", "token_id", name="uq_wallet_tokens_wallet_token"),
    )

    with op.batch_alter_table("wallets") as batch:
        batch.add_column(sa.Column("alias", sa.String(length=128), nullable=True))
        batch.add_column(sa.Column("is_active", sa.Boolean(), nullable=True))
        batch.add_column(sa.Column("deactivated_at", UTCDateTime(length=40), nullable=True))
        batch.add_column(sa.Column("blocked_until", UTCDateTime(length=40), nullable=True))

    with op.batch_alter_table("audit_log") as batch:
        batch.add_column(sa.Column("blocked_until", UTCDateTime(length=40), nullable=True))
    op.create_index("ix_audit_log_blocked_until", "audit_log", ["blocked_until"], unique=False)

    _merge_wallet_rows(op.get_bind())

    with op.batch_alter_table("wallets") as batch:
        batch.drop_constraint("uq_wallets_chain_address", type_="unique")
        batch.drop_constraint("chain_id_positive", type_="check")
        batch.drop_column("chain_id")
        batch.drop_column("network")
        batch.drop_column("label")
        batch.drop_column("is_own_wallet")
        batch.alter_column("alias", existing_type=sa.String(length=128), nullable=False)
        batch.alter_column("is_active", existing_type=sa.Boolean(), nullable=False)
        batch.create_unique_constraint("uq_wallets_address", ["address"])
        batch.create_check_constraint("address_lowercase", "address = lower(address)")
    op.create_index("ix_wallets_blocked_until", "wallets", ["blocked_until"], unique=False)


def downgrade() -> None:
    raise NotImplementedError(
        "La migración f3a8c1d5e902 no tiene downgrade: para volver atrás, restaure la "
        "copia de seguridad creada con BackupService antes de migrar."
    )
