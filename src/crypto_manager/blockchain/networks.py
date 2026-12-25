"""Redes soportadas y validación estricta del contrato nativo de USDC."""

from __future__ import annotations

from dataclasses import dataclass

from crypto_manager.config.constants import (
    CHAIN_BASE,
    CHAIN_POLYGON,
    NATIVE_USDC_CONTRACTS,
)

# Direcciones de USDC puente que NO deben confundirse con el USDC nativo.
BRIDGED_USDC_CONTRACTS: dict[int, dict[str, str]] = {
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
    native_usdc: str
    rpc_env_var: str
    default_rpc_url: str
    explorer: str


NETWORKS: dict[int, NetworkConfig] = {
    CHAIN_BASE: NetworkConfig(
        chain_id=CHAIN_BASE,
        name="base",
        native_usdc=NATIVE_USDC_CONTRACTS[CHAIN_BASE],
        rpc_env_var="BASE_RPC_URL",
        default_rpc_url="https://mainnet.base.org",
        explorer="https://basescan.org",
    ),
    CHAIN_POLYGON: NetworkConfig(
        chain_id=CHAIN_POLYGON,
        name="polygon",
        native_usdc=NATIVE_USDC_CONTRACTS[CHAIN_POLYGON],
        rpc_env_var="POLYGON_RPC_URL",
        default_rpc_url="https://polygon.drpc.org",
        explorer="https://polygonscan.com",
    ),
}


def native_usdc_for(chain_id: int) -> str:
    """Devuelve la dirección checksum del USDC nativo de la red."""
    try:
        return NETWORKS[chain_id].native_usdc
    except KeyError as exc:
        raise ValueError(f"Red no soportada: chain_id={chain_id}") from exc


def validate_native_usdc(chain_id: int, contract_address: str) -> str:
    """Exige coincidencia exacta (case-insensitive) con el USDC nativo.

    Rechaza explícitamente USDC puenteado (USDbC en Base, USDC.e en Polygon).
    """
    expected = native_usdc_for(chain_id)
    normalized = contract_address.strip().lower()
    if normalized == expected.lower():
        return expected
    bridged = BRIDGED_USDC_CONTRACTS.get(chain_id, {}).get(normalized)
    if bridged:
        raise ValueError(
            f"{bridged} no es USDC nativo en chain_id={chain_id}; "
            f"se requiere el contrato nativo {expected}"
        )
    raise ValueError(
        f"Contrato {contract_address} no coincide con el USDC nativo de "
        f"chain_id={chain_id} ({expected}); rechazado"
    )
