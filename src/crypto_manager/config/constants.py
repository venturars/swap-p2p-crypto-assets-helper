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

# Símbolos de stablecoins con paridad declarada frente al USD (1:1). El catálogo aporta
# los códigos de activo de cada despliegue; un activo fuera de esta regla se muestra sin valor.
USD_STABLECOIN_SYMBOLS: frozenset[str] = frozenset({"USDC", "USDT", "DAI"})
# Tasa fija frente a USD de códigos declarados explícitamente, además del catálogo.
USD_RATES_ACCEPTED: dict[str, Decimal] = {
    ASSET_USDC_BASE: Decimal("1"),
    ASSET_USDC_POLYGON: Decimal("1"),
}
