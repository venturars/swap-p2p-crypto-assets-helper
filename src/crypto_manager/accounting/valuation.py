"""Valoración en EUR de las patas de un enlace, con Decimal y tipos de la fecha del movimiento.

Reglas (RF-04): EUR se valora a sí mismo; una stablecoin USD usa el EUR/USD de la fuente o un
tipo manual si la fuente no lo ofrece; cualquier otra cripto usa el precio USD manual de la
persona convertido con el EUR/USD de la fecha del movimiento. Si falta un dato, la pata queda
``pending`` sin valor: no se inventa ningún tipo.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient, round_rate
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.config.settings import Settings
from crypto_manager.models import CatalogToken
from crypto_manager.operations.errors import DomainError, ExternalError

_CENT = Decimal("0.01")


def _positive_rate(value: Decimal) -> Decimal:
    """Tipo o precio a cuatro decimales; rechaza el valor que da cero o menos."""
    rounded = round_rate(value)
    if rounded <= 0:
        raise DomainError(
            "El tipo o el precio debe ser positivo con cuatro decimales",
            code="VALOR_NO_POSITIVO",
        )
    return rounded


@dataclass(frozen=True)
class LegValuation:
    """Resultado de valorar una pata: valor EUR y tipo o precio aplicado con su origen."""

    eur_value: Decimal | None
    usd_price: Decimal | None
    fx_rate_eur_usd: Decimal | None
    fx_rate_date: date | None
    fx_source: str | None
    fx_provider: str | None
    valuation_status: Literal["ok", "pending"]


def usd_amount_to_eur(amount: Decimal, rate: Decimal) -> Decimal:
    """Convierte un importe en USD a EUR con el tipo EUR/USD, a céntimos y ROUND_HALF_UP."""
    return (amount / rate).quantize(_CENT, rounding=ROUND_HALF_UP)


def usd_stablecoin_codes(session: Session, settings: Settings) -> set[str]:
    """Códigos de activo del catálogo cuyo símbolo es una stablecoin USD configurada."""
    symbols = settings.stablecoin_symbols()
    rows = session.execute(select(CatalogToken.asset_code, CatalogToken.symbol)).all()
    return {code for code, symbol in rows if symbol.strip().upper() in symbols}


def eur_usd_for_date(
    session: Session,
    settings: Settings,
    local_date: date,
    fx_client: FrankfurterFxClient | None = None,
) -> dict[str, Any] | None:
    """EUR/USD de la fecha: caché o fuente. ``None`` si no hay tipo en ninguna de las dos."""
    client = fx_client or FrankfurterFxClient(settings, session)
    try:
        return client.get_rate(rate_date=local_date, base="EUR", quote="USD")
    except ExternalError:
        return None


def _pending(usd_price: Decimal | None = None) -> LegValuation:
    return LegValuation(
        eur_value=None,
        usd_price=usd_price,
        fx_rate_eur_usd=None,
        fx_rate_date=None,
        fx_source=None,
        fx_provider=None,
        valuation_status="pending",
    )


def value_leg(
    session: Session,
    settings: Settings,
    *,
    asset_code: str,
    amount: Decimal,
    local_date: date,
    manual_fx_rate: Decimal | None = None,
    manual_usd_price: Decimal | None = None,
    fx_client: FrankfurterFxClient | None = None,
) -> LegValuation:
    """Valora una pata con el tipo de su fecha local; rechaza manuales que no le corresponden."""
    if asset_code == ASSET_EUR:
        if manual_fx_rate is not None or manual_usd_price is not None:
            raise DomainError(
                "Un tipo o precio manual no aplica a una pata en EUR",
                code="TIPO_MANUAL_NO_APLICA",
            )
        return LegValuation(
            eur_value=amount.quantize(_CENT, rounding=ROUND_HALF_UP),
            usd_price=None,
            fx_rate_eur_usd=None,
            fx_rate_date=None,
            fx_source="eur",
            fx_provider=None,
            valuation_status="ok",
        )

    if asset_code in usd_stablecoin_codes(session, settings):
        if manual_usd_price is not None:
            raise DomainError(
                "Un precio USD manual no aplica a una stablecoin USD",
                code="TIPO_MANUAL_NO_APLICA",
            )
        rate = eur_usd_for_date(session, settings, local_date, fx_client)
        if rate is not None:
            if manual_fx_rate is not None:
                raise DomainError(
                    "La fuente ofrece tipo EUR/USD para esta fecha; no se admite tipo manual",
                    code="TIPO_MANUAL_NO_NECESARIO",
                )
            source_rate = _positive_rate(rate["rate"])
            return LegValuation(
                eur_value=usd_amount_to_eur(amount, source_rate),
                usd_price=None,
                fx_rate_eur_usd=source_rate,
                fx_rate_date=rate["date"],
                fx_source=rate["source"],
                fx_provider=rate["provider"],
                valuation_status="ok",
            )
        if manual_fx_rate is not None:
            manual_rate = _positive_rate(manual_fx_rate)
            return LegValuation(
                eur_value=usd_amount_to_eur(amount, manual_rate),
                usd_price=None,
                fx_rate_eur_usd=manual_rate,
                fx_rate_date=local_date,
                fx_source="manual",
                fx_provider=None,
                valuation_status="ok",
            )
        return _pending()

    # Cripto que no es stablecoin USD: precio USD manual convertido con EUR/USD de la fecha.
    if manual_fx_rate is not None:
        raise DomainError(
            "Un tipo EUR/USD manual no aplica a una cripto que no es stablecoin USD",
            code="TIPO_MANUAL_NO_APLICA",
        )
    if manual_usd_price is None:
        return _pending()
    usd_price = _positive_rate(manual_usd_price)
    rate = eur_usd_for_date(session, settings, local_date, fx_client)
    if rate is None:
        return _pending(usd_price=usd_price)
    source_rate = _positive_rate(rate["rate"])
    usd_value = amount * usd_price
    return LegValuation(
        eur_value=usd_amount_to_eur(usd_value, source_rate),
        usd_price=usd_price,
        fx_rate_eur_usd=source_rate,
        fx_rate_date=rate["date"],
        fx_source="manual",
        fx_provider=rate["provider"],
        valuation_status="ok",
    )
