"""Constantes de red y de activos de la aplicación."""

CHAIN_BASE = 8453
CHAIN_POLYGON = 137

ASSET_EUR = "EUR"
# Cada despliegue en cadena se trata como activo económico y fiscal distinto.
ASSET_USDC_BASE = "USDC_BASE"
ASSET_USDC_POLYGON = "USDC_POLYGON"
ASSET_USDC_CODES: tuple[str, ...] = (ASSET_USDC_BASE, ASSET_USDC_POLYGON)
DISPLAY_TZ = "Europe/Madrid"
