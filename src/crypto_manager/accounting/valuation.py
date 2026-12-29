"""Valoración en EUR de los movimientos de un enlace, con Decimal y el tipo de la fecha del movimiento.

Reglas (RF-45 y RF-46): todo movimiento queda valorado con su importe completo. EUR vale por sí
mismo con tipo 1 y fuente ``eur``. Una stablecoin USD usa el EUR/USD de la fecha local: la fuente
configurada manda y, si no da tipo o no hay red, el tipo manual con fecha igual o anterior
(fuente ``manual``). Un día sin publicar usa el último día con tipo. Sin tipo, se rechaza con
``SIN_TIPO_EUR``. Otro activo se rechaza con
``ACTIVO_SIN_VALOR_EUR``, fuera de alcance por ahora.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import (
    MANUAL_SOURCE,
    FrankfurterFxClient,
    latest_rate_row,
    round_rate,
)
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.config.settings import Settings
from crypto_manager.models import CatalogToken
from crypto_manager.operations.errors import DomainError, ExternalError

_CENT = Decimal("0.01")
FX_SOURCE_EUR = "eur"


@dataclass(frozen=True)
class LegValuation:
    """Resultado de valorar un movimiento: valor EUR y tipo aplicado con su origen."""

    eur_value: Decimal
    fx_rate_eur_usd: Decimal
    fx_rate_date: date
    fx_source: str
    fx_provider: str | None


def usd_amount_to_eur(amount: Decimal, rate: Decimal) -> Decimal:
    """Convierte un importe en USD a EUR con el tipo EUR/USD, a céntimos y ROUND_HALF_UP."""
    return (amount / rate).quantize(_CENT, rounding=ROUND_HALF_UP)


def usd_stablecoin_codes(session: Session, settings: Settings) -> set[str]:
    """Códigos de activo del catálogo cuyo símbolo es una stablecoin USD configurada."""
    symbols = settings.stablecoin_symbols()
    rows = session.execute(select(CatalogToken.asset_code, CatalogToken.symbol)).all()
    return {code for code, symbol in rows if symbol.strip().upper() in symbols}


def has_local_rate(session: Session, settings: Settings, local_date: date) -> bool:
    """Hay tipo EUR/USD resoluble para la fecha local, sin consultar la red.

    Resuelve la fecha efectiva: vale el último tipo con fecha igual o anterior, en la caché de la
    fuente configurada o en el manual. Es la lectura de candidatos y de conciliación (RF-49, RF-50).
    """
    return (
        latest_rate_row(session, settings.fx_rate_source, local_date) is not None
        or latest_rate_row(session, MANUAL_SOURCE, local_date) is not None
    )


def eur_usd_for_date(
    session: Session,
    settings: Settings,
    local_date: date,
    fx_client: FrankfurterFxClient | None = None,
) -> dict[str, Any] | None:
    """EUR/USD de la fecha: consulta siempre la fuente; si no da tipo o no hay red, el manual.

    No cae a la última fila cacheada de la fuente (RF-13). El tipo manual guardado con fuente
    ``manual`` es la vía explícita y funciona sin red: si la fuente no responde o no tiene tipo,
    usa el manual con fecha igual o anterior, y su fecha efectiva es la del manual. ``None`` si
    tampoco hay manual.
    """
    client = fx_client or FrankfurterFxClient(settings, session)
    try:
        return client.get_rate(rate_date=local_date, base="EUR", quote="USD")
    except ExternalError:
        pass
    manual = latest_rate_row(session, MANUAL_SOURCE, local_date)
    if manual is None:
        return None
    return {
        "date": manual.rate_date,
        "base": manual.base_currency,
        "quote": manual.quote_currency,
        "rate": round_rate(Decimal(manual.rate)),
        "source": MANUAL_SOURCE,
        "provider": None,
        "cached": True,
    }


def value_leg(
    session: Session,
    settings: Settings,
    *,
    asset_code: str,
    amount: Decimal,
    local_date: date,
    fx_client: FrankfurterFxClient | None = None,
) -> LegValuation:
    """Valora el importe completo de un movimiento con el tipo de su fecha local.

    Lanza ``DomainError`` con ``SIN_TIPO_EUR`` si una stablecoin no tiene tipo para esa fecha y con
    ``ACTIVO_SIN_VALOR_EUR`` si el activo no es EUR ni stablecoin USD configurada.
    """
    if asset_code == ASSET_EUR:
        return LegValuation(
            eur_value=amount.quantize(_CENT, rounding=ROUND_HALF_UP),
            fx_rate_eur_usd=Decimal("1"),
            fx_rate_date=local_date,
            fx_source=FX_SOURCE_EUR,
            fx_provider=None,
        )

    if asset_code not in usd_stablecoin_codes(session, settings):
        raise DomainError(
            "Activo sin valor EUR: solo se valoran EUR y stablecoins USD configuradas",
            code="ACTIVO_SIN_VALOR_EUR",
        )

    rate = eur_usd_for_date(session, settings, local_date, fx_client)
    if rate is None:
        raise DomainError(
            f"Sin tipo EUR/USD para el {local_date.isoformat()}: fíjalo en el cuaderno de carteras",
            code="SIN_TIPO_EUR",
        )
    source_rate = round_rate(Decimal(str(rate["rate"])))
    if source_rate <= 0:
        raise DomainError(
            f"Sin tipo EUR/USD válido para el {local_date.isoformat()}: fíjalo en el cuaderno de"
            " carteras",
            code="SIN_TIPO_EUR",
        )
    return LegValuation(
        eur_value=usd_amount_to_eur(amount, source_rate),
        fx_rate_eur_usd=source_rate,
        fx_rate_date=rate["date"],
        fx_source=rate["source"],
        fx_provider=rate["provider"],
    )
