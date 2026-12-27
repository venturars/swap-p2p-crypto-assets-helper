"""Siembra del catálogo de prueba con los datos literales de la migración a9d3e6f1c825.

La usan conftest y los módulos que crean su base con ``ensure_schema``, que no siembra.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from crypto_manager.models import CatalogNetwork, CatalogToken

# Datos literales de la migración a9d3e6f1c825: el catálogo de prueba es el de la base real.
SEED_NETWORKS: tuple[dict[str, object], ...] = (
    {
        "chain_id": 8453,
        "name": "base",
        "explorer_url": "https://basescan.org",
        "rpc_url": "https://mainnet.base.org",
        "sync_start_date": date(2026, 1, 2),
    },
    {
        "chain_id": 137,
        "name": "polygon",
        "explorer_url": "https://polygonscan.com",
        "rpc_url": "https://polygon.drpc.org",
        "sync_start_date": date(2026, 1, 2),
    },
)
SEED_TOKENS: tuple[dict[str, object], ...] = (
    {
        "chain_id": 8453,
        "contract_address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        "symbol": "USDC",
        "decimals": 6,
        "asset_code": "USDC_BASE",
    },
    {
        "chain_id": 137,
        "contract_address": "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
        "symbol": "USDC",
        "decimals": 6,
        "asset_code": "USDC_POLYGON",
    },
)


def seed_catalog(session: Session) -> None:
    """Siembra redes y tokens USDC del catálogo; repetir la llamada no duplica filas."""
    for row in SEED_NETWORKS:
        exists = session.query(CatalogNetwork).filter_by(chain_id=row["chain_id"]).first()
        if exists is None:
            session.add(CatalogNetwork(activo=True, **row))
    session.flush()
    for row in SEED_TOKENS:
        exists = (
            session.query(CatalogToken)
            .filter_by(chain_id=row["chain_id"], contract_address=row["contract_address"])
            .first()
        )
        if exists is None:
            session.add(CatalogToken(activo=True, **row))
    session.flush()
