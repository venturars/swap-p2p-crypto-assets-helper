"""Redes EVM soportadas y validación estricta de contratos verificados."""

from __future__ import annotations

from dataclasses import dataclass

from crypto_manager.config.constants import CHAIN_BASE, CHAIN_POLYGON, VERIFIED_CONTRACTS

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
    """Parámetros de una red EVM soportada."""

    chain_id: int
    name: str
    rpc_env_var: str
    default_rpc_url: str
    explorer: str
    poa: bool = False


NETWORKS: dict[int, NetworkConfig] = {
    CHAIN_BASE: NetworkConfig(
        chain_id=CHAIN_BASE,
        name="base",
        rpc_env_var="BASE_RPC_URL",
        default_rpc_url="https://mainnet.base.org",
        explorer="https://basescan.org",
    ),
    CHAIN_POLYGON: NetworkConfig(
        chain_id=CHAIN_POLYGON,
        name="polygon",
        rpc_env_var="POLYGON_RPC_URL",
        default_rpc_url="https://polygon.drpc.org",
        explorer="https://polygonscan.com",
        poa=True,
    ),
}


def get_network(chain_id: int) -> NetworkConfig:
    """Devuelve la configuración de una red soportada."""
    try:
        return NETWORKS[chain_id]
    except KeyError as exc:
        raise ValueError(f"Red no soportada: chain_id={chain_id}") from exc


def contracts_for_chain(chain_id: int) -> dict[str, str]:
    """Devuelve {dirección checksum: código de activo} para la red indicada."""
    get_network(chain_id)
    return {
        address: asset_code
        for (cid, address), asset_code in VERIFIED_CONTRACTS.items()
        if cid == chain_id
    }


def validate_contract(chain_id: int, contract_address: str) -> tuple[str, str]:
    """Valida un contrato registrado y devuelve (código de activo, dirección checksum).

    La comparación ignora mayúsculas/minúsculas. Los contratos puenteados y
    cualquier dirección no registrada se rechazan explícitamente.
    """
    get_network(chain_id)
    normalized = contract_address.strip().lower()
    for (cid, checksum), asset_code in VERIFIED_CONTRACTS.items():
        if cid == chain_id and checksum.lower() == normalized:
            return asset_code, checksum

    excluded = EXCLUDED_CONTRACTS.get(chain_id, {}).get(normalized)
    if excluded:
        raise ValueError(f"{excluded} no es una emisión native verificada en chain_id={chain_id}")
    raise ValueError(f"Contrato {contract_address} no está registrado para chain_id={chain_id}")
