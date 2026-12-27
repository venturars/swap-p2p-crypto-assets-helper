"""Configuración de red EVM de solo lectura y validación de contratos frente al catálogo."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from crypto_manager.config.constants import CHAIN_BASE, CHAIN_POLYGON
from crypto_manager.models import CatalogToken

# Direcciones puenteadas conocidas que no deben confundirse con emisiones nativas.
EXCLUDED_CONTRACTS: dict[int, dict[str, str]] = {
    CHAIN_BASE: {
        "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca": "USDbC (bridged)",
    },
    CHAIN_POLYGON: {
        "0x2791bca1f2de4661ed88a30c99a7a9449aa84174": "USDC.e (PoS bridged)",
    },
}


@dataclass(frozen=True)
class NetworkConfig:
    """Parámetros de una red EVM del catálogo, incluida la URL del RPC."""

    chain_id: int
    name: str
    rpc_url: str
    explorer: str
    sync_start_date: date | None = None


def network_config_from_row(
    *,
    chain_id: int,
    name: str,
    rpc_url: str,
    explorer_url: str,
    sync_start_date: date | None = None,
) -> NetworkConfig:
    """Construye la configuración a partir de valores planos de la fila del catálogo."""
    return NetworkConfig(
        chain_id=chain_id,
        name=name,
        rpc_url=rpc_url,
        explorer=explorer_url,
        sync_start_date=sync_start_date,
    )


def validate_contract(
    token: CatalogToken | None, chain_id: int, contract_address: str
) -> tuple[str, str]:
    """Valida un contrato frente a la fila del catálogo y devuelve (código de activo, checksum).

    ``token`` es la fila de ``catalog_tokens`` de esa red y dirección, o None si no existe.
    Solo cuenta una fila activa; la comparación ignora mayúsculas. Los contratos puenteados
    (``EXCLUDED_CONTRACTS``) y cualquier dirección no registrada o dada de baja se rechazan.
    """
    normalized = contract_address.strip().lower()
    if (
        token is not None
        and token.activo
        and token.chain_id == chain_id
        and token.contract_address.lower() == normalized
    ):
        return token.asset_code, token.contract_address

    excluded = EXCLUDED_CONTRACTS.get(chain_id, {}).get(normalized)
    if excluded:
        raise ValueError(f"{excluded} no es una emisión native verificada en chain_id={chain_id}")
    raise ValueError(f"Contrato {contract_address} no está registrado para chain_id={chain_id}")
