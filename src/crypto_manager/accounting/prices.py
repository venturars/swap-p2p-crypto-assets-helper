"""Precios de activos y cálculo orientativo del cambio en caliente, con Decimal.

El tipo de cambio procede siempre de la API y no se persiste: el par fiat EUR/USD usa el
cliente Frankfurter existente sin `Session` (no cachea en `exchange_rates`) y los criptoactivos
consultan CoinGecko público (sin clave). Cada valoración en EUR va acompañada de la fuente de
donde sale la cotización (`SOURCE_FX`, `SOURCE_COINGECKO` o `None` para el EUR) y `quote_change`
la devuelve en `from_source` y `to_source`. La comisión de `quote_change` se calcula en euros
sobre el valor EUR de la entrada (`commission_eur`) y se descuenta en euros antes de convertir
el resultado al activo de destino. Ninguna función de este módulo escribe en la base de datos ni
inventa un precio: sin cotización o con fallo de red, lanza `ExternalError`.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import requests
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import (
    MANUAL_SOURCE,
    FrankfurterFxClient,
    resolve_commission_pct,
    round_rate,
)
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.config.settings import Settings
from crypto_manager.operations.errors import DomainError, ExternalError

_AMOUNT_QUANT = Decimal("0.000001")

SOURCE_FX = "Frankfurter (BCE)"
SOURCE_COINGECKO = "CoinGecko"


class CoinGeckoPriceClient:
    """Consulta `api.coingecko.com` (público, sin clave) y no escribe en base de datos."""

    def __init__(self, settings: Settings, http: requests.Session | None = None) -> None:
        self.settings = settings
        self.http = http or requests.Session()

    def get_price(self, symbol: str, vs: str = "eur") -> Decimal:
        """Precio de una unidad del activo en la divisa `vs`, a cuatro decimales.

        Traduce el símbolo al identificador de CoinGecko con el mapa de ajustes; sin mapeo
        lanza `DomainError` con código `ACTIVO_SIN_PRECIO`. Fallo de red, error HTTP, payload
        sin precio, precio no positivo o que redondea a cero: `ExternalError`.
        """
        code = symbol.strip().upper()
        asset_id = self.settings.coingecko_id_map().get(code)
        if asset_id is None:
            raise DomainError(
                f"Activo sin precio: {code} no tiene identificador de CoinGecko mapeado",
                code="ACTIVO_SIN_PRECIO",
            )
        vs_key = vs.strip().lower()
        url = f"{self.settings.coingecko_api_base_url.rstrip('/')}/simple/price"
        try:
            response = self.http.get(
                url, params={"ids": asset_id, "vs_currencies": vs_key}, timeout=15
            )
            response.raise_for_status()
            payload = response.json()
            price = round_rate(Decimal(str(payload[asset_id][vs_key])))
        except (requests.RequestException, KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise ExternalError("La API de precios no devolvió una cotización usable") from exc
        if not price.is_finite() or price <= 0:
            raise ExternalError(
                "La API de precios devolvió un precio no positivo o que redondea a cero"
            )
        return price


def asset_eur_quote(
    symbol: str,
    *,
    settings: Settings,
    fx: FrankfurterFxClient | None = None,
    coingecko: CoinGeckoPriceClient | None = None,
    session: Session | None = None,
) -> tuple[Decimal, str | None]:
    """Valor en EUR de una unidad del activo y la fuente de donde sale la cotización.

    EUR vale por sí mismo y su fuente es `None`; USD y las stablecoins USD configuradas usan el
    tipo EUR/USD del cliente Frankfurter (sin cachear en `exchange_rates`, salvo la lectura de
    tipos manuales con `FX_RATE_SOURCE=manual` cuando se pasa `session`) y valen `SOURCE_FX`;
    el resto de símbolos se valora en EUR con su precio de CoinGecko y vale `SOURCE_COINGECKO`.
    Reglas de error: símbolo sin mapeo, `DomainError` con código `ACTIVO_SIN_PRECIO`; fallo de
    red o cotización no usable, `ExternalError`.
    """
    code = symbol.strip().upper()
    if code == ASSET_EUR:
        return Decimal(1), None
    if code == "USD" or code in settings.stablecoin_symbols():
        read_session = session if settings.fx_rate_source == MANUAL_SOURCE else None
        client = fx or FrankfurterFxClient(settings, read_session)
        rate = round_rate(Decimal(str(client.get_rate()["rate"])))
        return Decimal(1) / rate, SOURCE_FX
    client = coingecko or CoinGeckoPriceClient(settings)
    return client.get_price(code, vs="eur"), SOURCE_COINGECKO


def asset_price_eur(
    symbol: str,
    *,
    settings: Settings,
    fx: FrankfurterFxClient | None = None,
    coingecko: CoinGeckoPriceClient | None = None,
    session: Session | None = None,
) -> Decimal:
    """Valor en EUR de una unidad del activo, siempre leído de la API o del tipo manual.

    Delega en `asset_eur_quote` y descarta la fuente: conserva firma y retorno `Decimal`.
    """
    price, _ = asset_eur_quote(
        symbol, settings=settings, fx=fx, coingecko=coingecko, session=session
    )
    return price


def quote_change(
    amount: Decimal,
    from_symbol: str,
    to_symbol: str,
    commission_pct: Decimal | None = None,
    *,
    settings: Settings,
    fx: FrankfurterFxClient | None = None,
    coingecko: CoinGeckoPriceClient | None = None,
    session: Session | None = None,
) -> dict[str, Any]:
    """Cambio orientativo: la comisión se descuenta en euros antes de convertir la salida.

    `tipo` es el cociente de los valores en EUR de las unidades de origen y destino, válido en
    ambos sentidos y también entre dos criptoactivos. La comisión se resuelve con
    `resolve_commission_pct` (rango [0, 1)) y se aplica al valor EUR de la entrada:
    `importe × precio_EUR_origen × pct`, en ambos sentidos y también de cripto a cripto. La
    salida neta es `(importe × precio_EUR_origen − comisión_EUR) / precio_EUR_destino`,
    equivalente a `entrada × tipo × (1 − comisión)`: el importe final a enviar no cambia.
    Devuelve el `amount` recibido sin alterar, los símbolos normalizados a mayúsculas
    `from_symbol` y `to_symbol`, la comisión en euros `commission_eur` y el neto `net_asset`,
    ambos `Decimal` cuantizados a seis decimales con ROUND_HALF_UP, más `commission_pct`,
    `rate`, `from_source` y `to_source`: la fuente de la cotización de cada pata (`SOURCE_FX`,
    `SOURCE_COINGECKO` o `None` para el EUR). Las fuentes son texto y nunca importes. No añade
    peticiones, no persiste nada y ningún cliente lleva `Session`.
    """
    if isinstance(amount, float):
        raise DomainError("El importe debe ser un decimal, no un float")
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise DomainError("El importe de entrada debe ser un decimal positivo")
    if isinstance(commission_pct, float):
        raise DomainError("La comisión debe ser un decimal, no un float")
    pct = resolve_commission_pct(commission_pct, settings)
    origin = from_symbol.strip().upper()
    target = to_symbol.strip().upper()
    price_from, from_source = asset_eur_quote(
        origin, settings=settings, fx=fx, coingecko=coingecko, session=session
    )
    price_to, to_source = asset_eur_quote(
        target, settings=settings, fx=fx, coingecko=coingecko, session=session
    )
    if price_to <= 0:
        raise ExternalError("La API de precios devolvió un destino sin valor EUR positivo")
    rate = price_from / price_to
    amount_eur = amount * price_from
    fee = (amount_eur * pct).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP)
    net = ((amount_eur - fee) / price_to).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP)
    return {
        "amount": amount,
        "from_symbol": origin,
        "to_symbol": target,
        "commission_eur": fee,
        "net_asset": net,
        "commission_pct": pct,
        "rate": rate.quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP),
        "from_source": from_source,
        "to_source": to_source,
    }
