"""Registro idempotente de carteras propias de solo lectura."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import NETWORKS
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.models import Wallet


def seed_default_wallets(session: Session, settings: Settings | None = None) -> list[Wallet]:
    """Registra las direcciones propias configuradas sin duplicar filas."""
    cfg = settings or get_settings()
    wallets: list[Wallet] = []
    for chain_id in cfg.chain_ids():
        if chain_id not in NETWORKS:
            raise ValueError(f"Red no soportada en configuración: chain_id={chain_id}")
        network = NETWORKS[chain_id]
        for idx, address in enumerate(cfg.wallet_addresses(), start=1):
            normalized = address.lower()
            existing = session.scalars(
                select(Wallet).where(
                    Wallet.chain_id == chain_id, Wallet.address == normalized
                )
            ).first()
            if existing is not None:
                wallets.append(existing)
                continue
            wallet = Wallet(
                address=normalized,
                display_address=Web3.to_checksum_address(address),
                chain_id=chain_id,
                network=network.name,
                label=f"Cartera {idx} · {network.name}",
                is_own_wallet=True,
            )
            session.add(wallet)
            session.flush()
            wallets.append(wallet)
    return wallets
