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


MANUAL_SOURCE = "manual"


def latest_rate_row(
    session: Session, source: str, on_or_before: date | None = None
) -> ExchangeRate | None:
    """Último tipo EUR/USD de una fuente con fecha igual o anterior a ``on_or_before``.

    Resuelve la fecha efectiva de un día sin publicar (fin de semana o festivo): el último día
    con tipo publicado. Sin fecha, devuelve el más reciente de la fuente. Solo lee la base.
    """
    query = select(ExchangeRate).where(
        ExchangeRate.base_currency == "EUR",
        ExchangeRate.quote_currency == "USD",
        ExchangeRate.source == source,
    )
    if on_or_before is not None:
        query = query.where(ExchangeRate.rate_date <= on_or_before)
    return session.scalars(query.order_by(ExchangeRate.rate_date.desc()).limit(1)).first()


def manual_rate_row(session: Session, rate_date: date) -> ExchangeRate | None:
    """Fila de tipo manual EUR/USD de esa fecha exacta (para no repetir el mismo día)."""
    return session.scalars(
        select(ExchangeRate).where(
            ExchangeRate.rate_date == rate_date,
            ExchangeRate.base_currency == "EUR",
            ExchangeRate.quote_currency == "USD",
            ExchangeRate.source == MANUAL_SOURCE,
        )
    ).first()


def save_manual_rate(session: Session, rate_date: date, rate: Decimal | str) -> ExchangeRate:
    """Guarda el tipo EUR/USD manual de una fecha, a cuatro decimales y sin proveedor.

    Rechaza un tipo que no sea decimal o no sea positivo tras redondear (``TIPO_NO_VALIDO``) y
    una fecha que ya tiene tipo manual (``TIPO_YA_EXISTE``). Una fila de la fuente configurada
    para la misma fecha no impide ni sustituye el tipo manual.
    """
    if isinstance(rate, float):
        raise DomainError("El tipo debe ser un decimal, no un float", code="TIPO_NO_VALIDO")
    try:
        value = round_rate(Decimal(str(rate)))
    except (ArithmeticError, ValueError) as exc:
        raise DomainError("El tipo EUR/USD no es un número válido", code="TIPO_NO_VALIDO") from exc
    if not value.is_finite() or value <= 0:
        raise DomainError("El tipo EUR/USD debe ser positivo", code="TIPO_NO_VALIDO")
    if manual_rate_row(session, rate_date) is not None:
        raise DomainError(
            f"Ya hay un tipo manual para el {rate_date.isoformat()}", code="TIPO_YA_EXISTE"
        )
    row = ExchangeRate(
        rate_date=rate_date,
        base_currency="EUR",
        quote_currency="USD",
        rate=value,
        source=MANUAL_SOURCE,
        provider=None,
        fetched_at=utcnow(),
    )
    session.add(row)
    session.flush()
    return row


class FrankfurterFxClient:
    """Consulta `api.frankfurter.dev/v2` (MIT, sin clave) y guarda en `exchange_rates` con fecha efectiva."""

    def __init__(
        self,
        settings: Settings,
        session: Session | None = None,
        http: requests.Session | None = None,
    ) -> None:
        self.settings = settings
        self.session = session
        self.http = http or requests.Session()

    def get_rate(
        self,
        rate_date: date | None = None,
        *,
        base: str = "EUR",
        quote: str = "USD",
    ) -> dict[str, Any]:
        """Tipo EUR/USD de la fecha consultando siempre la fuente configurada (RF-13).

        La fuente manda: sin red o sin tipo, lanza ``ExternalError`` y no devuelve la última
        fila cacheada. Con fuente ``manual`` no hay red: lee el último tipo manual con fecha
        igual o anterior. La fila que devuelve la fuente se guarda con su fecha efectiva.
        """
        source = self.settings.fx_rate_source
        provider = self.settings.fx_rate_provider
        if source == MANUAL_SOURCE:
            return self._manual_rate(rate_date, base, quote)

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
            raise ExternalError(
                "No se pudo obtener el tipo de cambio de la fuente configurada; "
                "introduce un tipo manual para esa fecha desde el cuaderno de carteras"
            ) from exc
        if not rate.is_finite() or rate <= 0:
            raise ExternalError("La fuente devolvió un tipo de cambio no positivo")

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

    def _manual_rate(self, rate_date: date | None, base: str, quote: str) -> dict[str, Any]:
        """Tipo manual más reciente con fecha igual o anterior; sin red."""
        row = (
            None
            if self.session is None or base != "EUR" or quote != "USD"
            else latest_rate_row(self.session, MANUAL_SOURCE, rate_date)
        )
        if row is None:
            raise ExternalError(
                "Sin tipo de cambio manual para esa fecha: introdúcelo en el cuaderno de carteras "
                "o configura FX_RATE_SOURCE=frankfurter"
            )
        return {
            "date": row.rate_date,
            "base": row.base_currency,
            "quote": row.quote_currency,
            "rate": round_rate(Decimal(row.rate)),
            "source": MANUAL_SOURCE,
            "provider": None,
            "cached": True,
        }
