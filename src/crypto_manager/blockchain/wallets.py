"""Validación de direcciones EVM y registro de tokens verificados de las carteras."""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import validate_contract
from crypto_manager.models import Asset, Token
from crypto_manager.repositories import catalog

ASSET_TYPE_CRYPTO = "crypto"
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
    """Crea o reutiliza el activo y el token de la red a partir de la fila activa del catálogo.

    El símbolo, los decimales y el código de activo salen de ``catalog_tokens``. Repetir la
    llamada no crea filas nuevas. Lanza ``ValueError`` si el contrato no está activo en el
    catálogo o es un puenteado.
    """
    _, checksum = normalize_evm_address(contract_address)
    row = catalog.get_token(session, chain_id, checksum)
    asset_code, checksum = validate_contract(row, chain_id, contract_address)
    network = catalog.get_network(session, chain_id)
    if row is None or network is None:  # validate_contract ya lo impide; el tipo lo confirma
        raise ValueError(f"Contrato {contract_address} no está registrado para chain_id={chain_id}")

    asset = session.scalars(select(Asset).where(Asset.code == asset_code)).first()
    if asset is None:
        asset = Asset(
            code=asset_code,
            name=f"{row.symbol} {network.name.capitalize()}",
            asset_type=ASSET_TYPE_CRYPTO,
            decimals=row.decimals,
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
            symbol=row.symbol,
            decimals=row.decimals,
            asset=asset,
            is_native_issuance=True,
        )
        session.add(token)
        session.flush()
    return token
