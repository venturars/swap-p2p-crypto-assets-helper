"""Constantes de red y de activos de la aplicación."""

from decimal import Decimal

CHAIN_BASE = 8453
CHAIN_POLYGON = 137

ASSET_EUR = "EUR"
# Cada despliegue en cadena se trata como activo económico y fiscal distinto.
ASSET_USDC_BASE = "USDC_BASE"
ASSET_USDC_POLYGON = "USDC_POLYGON"
ASSET_USDC_CODES: tuple[str, ...] = (ASSET_USDC_BASE, ASSET_USDC_POLYGON)
DISPLAY_TZ = "Europe/Madrid"

# Monedas con valor en USD y su tasa fija frente a USD (1:1). Una moneda fuera de este
# mapa no tiene valor USD: quien la muestra indica «sin valor», sin inventar importe.
USD_RATES_ACCEPTED: dict[str, Decimal] = {
    ASSET_USDC_BASE: Decimal("1"),
    ASSET_USDC_POLYGON: Decimal("1"),
}

# Registro de contratos ERC-20 verificados: (chain_id, dirección checksum) -> código de activo.
# Entrada inicial: USDC nativo emitido por Circle en Base y Polygon PoS.
VERIFIED_CONTRACTS: dict[tuple[int, str], str] = {
    (CHAIN_BASE, "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"): ASSET_USDC_BASE,
    (CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"): ASSET_USDC_POLYGON,
}
