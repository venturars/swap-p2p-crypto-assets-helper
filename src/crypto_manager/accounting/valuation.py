"""Valoración en EUR de los movimientos de un enlace, con Decimal y el tipo de la fecha del movimiento.

Reglas (RF-38): EUR se valora a sí mismo; una stablecoin USD usa el EUR/USD diario de la fuente
(caché o red) de la fecha local del movimiento. Cualquier otra cripto, o una stablecoin sin tipo,
queda ``pending`` sin valor: no hay tipo ni precio manual que lo complete.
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
from crypto_manager.operations.errors import ExternalError

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class LegValuation:
    """Resultado de valorar un movimiento: valor EUR y tipo aplicado con su origen."""

    eur_value: Decimal | None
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


def _pending() -> LegValuation:
    return LegValuation(
        eur_value=None,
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
    fx_client: FrankfurterFxClient | None = None,
) -> LegValuation:
    """Valora el importe completo de un movimiento con el tipo de su fecha local."""
    if asset_code == ASSET_EUR:
        return LegValuation(
            eur_value=amount.quantize(_CENT, rounding=ROUND_HALF_UP),
            fx_rate_eur_usd=None,
            fx_rate_date=None,
            fx_source="eur",
            fx_provider=None,
            valuation_status="ok",
        )

    if asset_code not in usd_stablecoin_codes(session, settings):
        return _pending()

    rate = eur_usd_for_date(session, settings, local_date, fx_client)
    if rate is None:
        return _pending()
    source_rate = round_rate(Decimal(str(rate["rate"])))
    if source_rate <= 0:
        # Un tipo no positivo de la fuente no sirve para valorar: el movimiento queda pendiente.
        return _pending()
    return LegValuation(
        eur_value=usd_amount_to_eur(amount, source_rate),
        fx_rate_eur_usd=source_rate,
        fx_rate_date=rate["date"],
        fx_source=rate["source"],
        fx_provider=rate["provider"],
        valuation_status="ok",
    )
