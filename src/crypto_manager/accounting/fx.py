"""Cliente gratuito de tipos de cambio BCE vía Frankfurter y cálculo de comisión."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate
from crypto_manager.models.types import utcnow
from crypto_manager.operations.errors import DomainError, ExternalError

_AMOUNT_QUANT = Decimal("0.000001")
RATE_QUANT = Decimal("0.0001")


def round_rate(value: Decimal) -> Decimal:
    """Redondea un tipo o precio a cuatro decimales con ROUND_HALF_UP."""
    return value.quantize(RATE_QUANT, rounding=ROUND_HALF_UP)


def resolve_commission_pct(override: Decimal | None, settings: Settings) -> Decimal:
    """Devuelve la comisión de la operación o la global por defecto."""
    pct = settings.default_commission_pct if override is None else override
    if not (Decimal(0) <= pct < Decimal(1)):
        raise DomainError("La comisión debe estar en [0, 1)")
    return pct


def quote_commission(
    eur_amount: Decimal,
    rate_eur_usd: Decimal,
    commission_pct: Decimal | None = None,
    *,
    settings: Settings | None = None,
) -> dict[str, Decimal]:
    """Calcula bruto, comisión y neto en unidades del activo (Decimal exacto).

    `rate_eur_usd` es el contravalor en USD (o USDC 1:1) de 1 EUR.
    """
    from crypto_manager.config import get_settings

    cfg = settings or get_settings()
    if eur_amount <= 0 or rate_eur_usd <= 0:
        raise DomainError("El importe y el tipo de cambio deben ser positivos")
    pct = resolve_commission_pct(commission_pct, cfg)
    gross = (eur_amount * rate_eur_usd).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP)
    fee = (gross * pct).quantize(_AMOUNT_QUANT, rounding=ROUND_HALF_UP)
    return {
        "gross_asset": gross,
        "commission_asset": fee,
        "net_asset": gross - fee,
        "commission_pct": pct,
    }


class FrankfurterFxClient:
    """Consulta `api.frankfurter.dev/v2` (MIT, sin clave) y cachea en `exchange_rates`."""

    def __init__(
        self,
        settings: Settings,
        session: Session | None = None,
        http: requests.Session | None = None,
    ) -> None:
        self.settings = settings
        self.session = session
        self.http = http or requests.Session()

    def _cached_rate(
        self, rate_date: date | None, base: str, quote: str, source: str
    ) -> dict[str, Any] | None:
        """Devuelve la fila más reciente de ``exchange_rates`` para esa fuente y par."""
        if self.session is None:
            return None
        cached = self.session.scalars(
            select(ExchangeRate).where(
                ExchangeRate.rate_date == rate_date,
                ExchangeRate.base_currency == base,
                ExchangeRate.quote_currency == quote,
                ExchangeRate.source == source,
            )
            if rate_date is not None
            else select(ExchangeRate)
            .where(
                ExchangeRate.base_currency == base,
                ExchangeRate.quote_currency == quote,
                ExchangeRate.source == source,
            )
            .order_by(ExchangeRate.rate_date.desc())
            .limit(1)
        ).first()
        if cached is None:
            return None
        rate = round_rate(cached.rate)
        if rate <= 0:
            return None
        return {
            "date": cached.rate_date,
            "base": cached.base_currency,
            "quote": cached.quote_currency,
            "rate": rate,
            "source": cached.source,
            "provider": cached.provider,
            "cached": True,
        }

    def get_rate(
        self,
        rate_date: date | None = None,
        *,
        base: str = "EUR",
        quote: str = "USD",
    ) -> dict[str, Any]:
        """Devuelve tipo de referencia con fecha, fuente y proveedor, sin inventar valores.

        Sin fecha consulta primero la fuente; si no responde, devuelve la última fila cacheada
        de esa fuente con su fecha efectiva (RF-13). Con fecha, la caché va primero.
        """
        source = self.settings.fx_rate_source
        provider = self.settings.fx_rate_provider
        if rate_date is not None or source == "manual":
            cached = self._cached_rate(rate_date, base, quote, source)
            if cached is not None:
                return cached
        if source == "manual":
            raise ExternalError(
                "Sin tipo de cambio manual en exchange_rates: introduce un tipo con su fecha "
                "y fuente, o configura FX_RATE_SOURCE=frankfurter"
            )

        params: dict[str, str] = {"providers": provider}
        if rate_date is not None:
            params["date"] = rate_date.isoformat()
        url = f"{self.settings.fx_api_base_url.rstrip('/')}/rate/{base.lower()}/{quote.lower()}"
        try:
            response = self.http.get(url, params=params, timeout=15)
            response.raise_for_status()
            payload = response.json()
            rate = round_rate(Decimal(str(payload["rate"])))
            resolved_date = date.fromisoformat(payload["date"])
        except (requests.RequestException, KeyError, ValueError) as exc:
            if rate_date is None:
                cached = self._cached_rate(None, base, quote, source)
                if cached is not None:
                    return cached
            raise ExternalError(
                "No se pudo obtener el tipo de cambio de Frankfurter; "
                "introduce un tipo manual con su fecha y fuente"
            ) from exc
        if rate <= 0:
            raise ExternalError("Frankfurter devolvió un tipo de cambio no positivo")

        if self.session is not None:
            existing = self.session.scalars(
                select(ExchangeRate).where(
                    ExchangeRate.rate_date == resolved_date,
                    ExchangeRate.base_currency == base,
                    ExchangeRate.quote_currency == quote,
                    ExchangeRate.source == source,
                )
            ).first()
            if existing is None:
                self.session.add(
                    ExchangeRate(
                        rate_date=resolved_date,
                        base_currency=base,
                        quote_currency=quote,
                        rate=rate,
                        source=source,
                        provider=provider,
                        fetched_at=utcnow(),
                    )
                )
                self.session.flush()
        return {
            "date": resolved_date,
            "base": base,
            "quote": quote,
            "rate": rate,
            "source": source,
            "provider": provider,
            "cached": False,
        }
