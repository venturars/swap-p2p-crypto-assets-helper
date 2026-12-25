"""Registro idempotente de carteras propias de solo lectura."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import NETWORKS
from crypto_manager.config.constants import INITIAL_CHAIN_IDS, OWN_WALLET_ADDRESSES
from crypto_manager.models import Wallet


def seed_default_wallets(session: Session) -> list[Wallet]:
    """Registra las direcciones propias en las redes iniciales sin duplicar filas."""
    wallets: list[Wallet] = []
    for chain_id in INITIAL_CHAIN_IDS:
        network = NETWORKS[chain_id]
        for idx, address in enumerate(OWN_WALLET_ADDRESSES, start=1):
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
