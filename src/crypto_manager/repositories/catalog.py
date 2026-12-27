"""Consultas del catálogo de redes y tokens. No escribe filas ni auditoría: lo hace el servicio."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import CatalogNetwork, CatalogToken


def list_networks(session: Session, *, include_inactive: bool = False) -> list[CatalogNetwork]:
    stmt = select(CatalogNetwork).order_by(CatalogNetwork.chain_id)
    if not include_inactive:
        stmt = stmt.where(CatalogNetwork.activo.is_(True))
    return list(session.scalars(stmt).all())


def get_network(session: Session, chain_id: int) -> CatalogNetwork | None:
    return session.scalars(
        select(CatalogNetwork).where(CatalogNetwork.chain_id == chain_id)
    ).one_or_none()


def get_network_by_name(session: Session, name: str) -> CatalogNetwork | None:
    return session.scalars(select(CatalogNetwork).where(CatalogNetwork.name == name)).one_or_none()


def list_tokens(
    session: Session, *, chain_id: int | None = None, include_inactive: bool = False
) -> list[CatalogToken]:
    stmt = select(CatalogToken).order_by(CatalogToken.chain_id, CatalogToken.asset_code)
    if chain_id is not None:
        stmt = stmt.where(CatalogToken.chain_id == chain_id)
    if not include_inactive:
        stmt = stmt.where(CatalogToken.activo.is_(True))
    return list(session.scalars(stmt).all())


def get_token(session: Session, chain_id: int, contract_address: str) -> CatalogToken | None:
    return session.scalars(
        select(CatalogToken).where(
            CatalogToken.chain_id == chain_id,
            CatalogToken.contract_address == contract_address,
        )
    ).one_or_none()


def get_token_by_asset(session: Session, asset_code: str) -> CatalogToken | None:
    return session.scalars(
        select(CatalogToken).where(CatalogToken.asset_code == asset_code)
    ).one_or_none()
