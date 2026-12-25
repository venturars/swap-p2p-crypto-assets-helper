"""Constantes de red y de activos de la aplicación."""

CHAIN_BASE = 8453
CHAIN_POLYGON = 137

ASSET_EUR = "EUR"
# Cada despliegue en cadena se trata como activo económico y fiscal distinto.
ASSET_USDC_BASE = "USDC_BASE"
ASSET_USDC_POLYGON = "USDC_POLYGON"
ASSET_USDC_CODES: tuple[str, ...] = (ASSET_USDC_BASE, ASSET_USDC_POLYGON)
DISPLAY_TZ = "Europe/Madrid"

# Registro de contratos ERC-20 verificados: (chain_id, dirección checksum) -> código de activo.
# Entrada inicial: USDC nativo emitido por Circle en Base y Polygon PoS.
VERIFIED_CONTRACTS: dict[tuple[int, str], str] = {
    (CHAIN_BASE, "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"): ASSET_USDC_BASE,
    (CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"): ASSET_USDC_POLYGON,
}

# Direcciones propias de cartera (públicas, de solo lectura; nunca claves privadas).
OWN_WALLET_ADDRESSES: tuple[str, ...] = (
    "0x99786fb0c8A42562F339A0675db82edD3415Ab56",
    "0x3efBd6A1dAbEB972920119b8411492D8Bee765FE",
)
INITIAL_CHAIN_IDS: tuple[int, ...] = (CHAIN_BASE, CHAIN_POLYGON)
