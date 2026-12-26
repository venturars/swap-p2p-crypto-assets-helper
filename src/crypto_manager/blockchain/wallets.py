"""Registro idempotente de carteras propias de solo lectura."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import (
    NETWORKS,
    contracts_for_chain,
    get_network,
    validate_contract,
)
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.models import Asset, Token, Wallet, WalletNetwork, WalletToken

USDC_DECIMALS = 6
USDC_SYMBOL = "USDC"
ASSET_TYPE_CRYPTO = "crypto"
ALIAS_PREFIX = "Cartera"
_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def normalize_evm_address(raw: str) -> tuple[str, str]:
    """Valida una dirección EVM y devuelve (minúscula, checksum EIP-55).

    Recorta los espacios alrededor. El mensaje de error no incluye la dirección completa.
    """
    cleaned = (raw or "").strip()
    if not _ADDRESS_RE.match(cleaned):
        raise ValueError("Dirección EVM no válida: formato esperado 0x más 40 caracteres hex")
    return cleaned.lower(), Web3.to_checksum_address(cleaned)


def ensure_chain_token(session: Session, chain_id: int, contract_address: str) -> Token:
    """Crea o reutiliza el activo y el token USDC de la red a partir de VERIFIED_CONTRACTS.

    Repetir la llamada no crea filas nuevas. Lanza ``ValueError`` si el contrato no está
    registrado como emisión nativa verificada.
    """
    asset_code, checksum = validate_contract(chain_id, contract_address)
    network = get_network(chain_id)

    asset = session.scalars(select(Asset).where(Asset.code == asset_code)).first()
    if asset is None:
        asset = Asset(
            code=asset_code,
            name=f"{USDC_SYMBOL} {network.name.capitalize()}",
            asset_type=ASSET_TYPE_CRYPTO,
            decimals=USDC_DECIMALS,
        )
        session.add(asset)
        session.flush()

    token = session.scalars(
        select(Token).where(Token.chain_id == chain_id, Token.contract_address == checksum)
    ).first()
    if token is None:
        token = Token(
            chain_id=chain_id,
            contract_address=checksum,
            original_address=checksum,
            symbol=USDC_SYMBOL,
            decimals=USDC_DECIMALS,
            asset=asset,
            is_native_issuance=True,
        )
        session.add(token)
        session.flush()
    return token


def seed_default_wallets(session: Session, settings: Settings | None = None) -> list[Wallet]:
    """Crea una cartera activa por cada dirección de ``.env`` que aún no exista.

    La cartera nueva recibe las redes de ``chain_id`` configurados y el USDC verificado de
    cada red. Una dirección ya registrada no se modifica: no se reactiva ni se le añaden
    redes o tokens que la persona haya quitado (RF-14).
    """
    cfg = settings or get_settings()
    chain_ids = cfg.chain_ids()
    for chain_id in chain_ids:
        if chain_id not in NETWORKS:
            raise ValueError(f"Red no soportada en configuración: chain_id={chain_id}")

    wallets: list[Wallet] = []
    for idx, raw_address in enumerate(cfg.wallet_addresses(), start=1):
        normalized, checksum = normalize_evm_address(raw_address)
        existing = session.scalars(select(Wallet).where(Wallet.address == normalized)).first()
        if existing is not None:
            wallets.append(existing)
            continue

        wallet = Wallet(
            alias=f"{ALIAS_PREFIX} {idx}",
            address=normalized,
            display_address=checksum,
            is_active=True,
        )
        session.add(wallet)
        session.flush()
        for chain_id in chain_ids:
            session.add(WalletNetwork(wallet_id=wallet.id, chain_id=chain_id))
            contract = next(iter(contracts_for_chain(chain_id)), None)
            if contract is not None:
                token = ensure_chain_token(session, chain_id, contract)
                session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
        session.flush()
        wallets.append(wallet)
    return wallets
