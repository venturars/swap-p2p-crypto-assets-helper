"""Valoración de movimientos (RF-38), tipo vigente (RF-13) y reglas sin campos manuales.

Cubre RF-38 y RNF-06: EUR se valora a sí mismo, una stablecoin USD usa el EUR/USD diario y el
resto queda pendiente sin valor. El cliente real de Frankfurter se prueba con un ``http`` falso;
ninguna prueba sale a la red.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import requests
from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    banco,
    bloquear_red,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    movimiento_enlace,
)
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.accounting.valuation import (
    eur_usd_for_date,
    usd_amount_to_eur,
    usd_stablecoin_codes,
    value_leg,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.schemas import LinkLegInput
from crypto_manager.operations.transfer_links import TransferLinkService

JUNIO_09 = date(2026, 6, 9)
JUNIO_10 = date(2026, 6, 10)
JUNIO_12 = date(2026, 6, 12)
JUNIO_13 = date(2026, 6, 13)


class _Respuesta:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return self._payload


class _Http:
    """Sustituto de ``requests.Session`` con respuesta fija o con error de red."""

    def __init__(self, payload: dict[str, object] | None = None, error: bool = False) -> None:
        self.payload = payload
        self.error = error
        self.calls = 0

    def get(self, _url: str, *, params: dict[str, str], timeout: int) -> _Respuesta:
        self.calls += 1
        if self.error or self.payload is None:
            raise requests.ConnectionError("sin red")
        return _Respuesta(self.payload)


class _FuenteFija:
    """Cliente de tipos inyectado en ``value_leg``: tabla por fecha o fallo de fuente."""

    def __init__(self, tabla: dict[date, tuple[str, date]]) -> None:
        self.tabla = tabla

    def get_rate(
        self, rate_date: date | None = None, *, base: str = "EUR", quote: str = "USD"
    ) -> dict[str, Any]:
        if rate_date not in self.tabla:
            raise ExternalError("sin tipo")
        tipo, efectiva = self.tabla[rate_date]
        return {
            "date": efectiva,
            "base": base,
            "quote": quote,
            "rate": Decimal(tipo),
            "source": "frankfurter",
            "provider": "ecb",
            "cached": False,
        }


def _ahora() -> Any:
    from datetime import UTC, datetime

    return datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def _valorar(session: Session, settings: Settings, fuente: Any, **kwargs: Any) -> Any:
    return value_leg(session, settings, fx_client=fuente, **kwargs)


# ----- funciones puras y valor de cada movimiento -------------------------------------------------


def test_usd_amount_to_eur_redondea_a_centimos_medio_hacia_arriba() -> None:
    assert usd_amount_to_eur(Decimal("100"), Decimal("1.08")) == Decimal("92.59")
    assert usd_amount_to_eur(Decimal("0.125"), Decimal("1")) == Decimal("0.13")


def test_stablecoins_del_catalogo_y_no_stablecoins(session: Session, settings: Settings) -> None:
    codigos = usd_stablecoin_codes(session, settings)
    assert {"USDC_BASE", "USDC_POLYGON"} <= codigos
    assert "TKN_BASE" not in codigos


def test_movimiento_en_eur_vale_su_importe_redondeado_a_centimos(
    session: Session, settings: Settings
) -> None:
    valor = _valorar(
        session, settings, None, asset_code="EUR", amount=Decimal("60"), local_date=JUNIO_10
    )
    assert valor.eur_value == Decimal("60.00")
    assert valor.fx_source == "eur"
    assert valor.valuation_status == "ok"

    medio = _valorar(
        session, settings, None, asset_code="EUR", amount=Decimal("0.125"), local_date=JUNIO_10
    )
    assert medio.eur_value == Decimal("0.13")


def test_stablecoin_usa_el_tipo_diario_del_movimiento(session: Session, settings: Settings) -> None:
    """RF-38: 100 USDC con EUR/USD 1,08 de la fecha local valen 92,59 EUR."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
    )

    assert valor.valuation_status == "ok"
    assert valor.eur_value == Decimal("92.59")
    assert valor.fx_rate_eur_usd == Decimal("1.08")
    assert valor.fx_rate_date == JUNIO_10
    assert valor.fx_source == "frankfurter"
    assert valor.fx_provider == "ecb"


def test_stablecoin_sin_tipo_de_la_fecha_queda_pendiente_sin_valor(
    session: Session, settings: Settings
) -> None:
    """RF-38: sin tipo para la fecha no se inventa ninguno; el movimiento queda pendiente."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
    )

    assert valor.valuation_status == "pending"
    assert valor.eur_value is None
    assert valor.fx_rate_eur_usd is None
    assert valor.fx_source is None


def test_tipo_no_positivo_de_la_fuente_deja_el_movimiento_pendiente(
    session: Session, settings: Settings
) -> None:
    """Un tipo que redondea a cero no sirve para valorar: el movimiento queda pendiente."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("0.00001", JUNIO_10)}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
    )

    assert valor.valuation_status == "pending"
    assert valor.eur_value is None


def test_tipo_de_la_fuente_se_redondea_antes_de_valorar(
    session: Session, settings: Settings
) -> None:
    """RF-26: el tipo 1,08559 de la fuente se valora como 1,0856: 100 USDC valen 92,11 EUR."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08559", JUNIO_10)}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
    )

    assert valor.fx_rate_eur_usd == Decimal("1.0856")
    assert valor.eur_value == Decimal("92.11")


@pytest.mark.parametrize("asset_code", ["TKN_BASE", "BTC_BASE"])
def test_cripto_que_no_es_stablecoin_queda_pendiente_aunque_haya_tipo(
    session: Session, settings: Settings, asset_code: str
) -> None:
    """RF-38: cualquier otra cripto queda pendiente; no hay precio USD manual que la complete."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
        asset_code=asset_code,
        amount=Decimal("50"),
        local_date=JUNIO_10,
    )

    assert valor.valuation_status == "pending"
    assert valor.eur_value is None
    assert valor.fx_rate_eur_usd is None


def test_valor_no_admite_tipos_ni_precios_manuales(session: Session, settings: Settings) -> None:
    with pytest.raises(TypeError):
        value_leg(  # type: ignore[call-arg]
            session,
            settings,
            asset_code="USDC_BASE",
            amount=Decimal("1"),
            local_date=JUNIO_10,
            manual_fx_rate=Decimal("1.1"),
        )


def test_movimiento_no_acepta_campos_manuales_en_el_esquema() -> None:
    with pytest.raises(ValidationError):
        LinkLegInput(
            source_kind="chain",
            source_id=1,
            manual_usd_price=Decimal("2"),  # type: ignore[call-arg]
        )
    with pytest.raises(ValidationError):
        LinkLegInput(
            source_kind="bank",
            source_id=1,
            manual_fx_rate=Decimal("1.1"),  # type: ignore[call-arg]
        )


def test_sin_tipo_queda_pendiente_y_se_completa_al_llegar_el_tipo(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Sin tipo en la fuente, el enlace queda pendiente; al corregirlo con la fuente disponible
    se valora con el tipo de la fecha del movimiento."""
    instalar_tipos({})
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="50",
        direccion="outgoing",
    )
    entrada = banco(session, dia=JUNIO_10, importe="60.00", direccion="incoming")
    session.commit()
    servicio = TransferLinkService(session, settings)
    link = servicio.create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("chain", salida.id),
        )
    )
    assert link["status"] == "pendiente"
    assert link["profit_eur"] is None
    pendiente = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert pendiente["valuation_status"] == "pending"
    assert pendiente["amount"] == Decimal("50")

    instalar_tipos({JUNIO_10: ("1.10", JUNIO_10)})
    corregido = servicio.update_link(
        link["id"],
        enlace(
            entrada=movimiento_enlace("bank", entrada.id),
            salida=movimiento_enlace("chain", salida.id),
        ),
    )

    assert corregido["status"] == "ok"
    valorada = next(leg for leg in corregido["legs"] if leg["side"] == "outgoing")
    assert valorada["fx_source"] == "frankfurter"
    assert valorada["eur_value"] == Decimal("45.45")
    assert valorada["fx_rate_date"] == JUNIO_10
    assert corregido["profit_eur"] == Decimal("14.55")


def test_eur_usd_para_fecha_sin_fuente_devuelve_none(session: Session, settings: Settings) -> None:
    assert eur_usd_for_date(session, settings, JUNIO_10, _FuenteFija({})) is None


def test_fecha_efectiva_de_fin_de_semana_viene_de_la_fuente(
    session: Session, settings: Settings
) -> None:
    """Escenario 6: el sábado la fuente devuelve el viernes y el movimiento guarda esa fecha."""
    http = _Http({"date": "2026-06-12", "rate": 1.08})
    cliente = FrankfurterFxClient(settings, session, http=http)

    valor = value_leg(
        session,
        settings,
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_13,
        fx_client=cliente,
    )

    assert valor.fx_rate_date == JUNIO_12
    assert valor.fx_source == "frankfurter"
    assert valor.fx_provider == "ecb"
    assert valor.eur_value == Decimal("92.59")
    guardado = session.scalars(select(ExchangeRate)).one()
    assert guardado.rate_date == JUNIO_12


def test_tipo_vigente_consulta_red_antes_que_cache(session: Session, settings: Settings) -> None:
    """Escenario 14 (RF-13): sin fecha, la red manda; sin red, la caché con su fecha."""
    session.add(
        ExchangeRate(
            rate_date=JUNIO_09,
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.07"),
            source="frankfurter",
            provider="ecb",
            fetched_at=_ahora(),
        )
    )
    session.commit()
    red = FrankfurterFxClient(settings, session, http=_Http({"date": "2026-06-10", "rate": 1.08}))

    vigente = red.get_rate(base="EUR", quote="USD")
    assert vigente["rate"] == Decimal("1.08")
    assert vigente["date"] == JUNIO_10
    assert vigente["cached"] is False

    sin_red_http = _Http(error=True)
    caida = FrankfurterFxClient(settings, session, http=sin_red_http).get_rate(
        base="EUR", quote="USD"
    )
    assert sin_red_http.calls == 1
    assert caida["rate"] == Decimal("1.08")
    assert caida["date"] == JUNIO_10
    assert caida["cached"] is True


def test_tipo_vigente_sin_red_y_sin_cache_lanza_error(session: Session, settings: Settings) -> None:
    cliente = FrankfurterFxClient(settings, session, http=_Http(error=True))
    with pytest.raises(ExternalError):
        cliente.get_rate(base="EUR", quote="USD")


def test_tipo_con_fecha_no_cambia_y_usa_cache_primero(session: Session, settings: Settings) -> None:
    """RF-13: con fecha, la caché va primero y no se llama a la red."""
    session.add(
        ExchangeRate(
            rate_date=JUNIO_10,
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.08"),
            source="frankfurter",
            provider="ecb",
            fetched_at=_ahora(),
        )
    )
    session.commit()
    http = _Http({"date": "2026-06-10", "rate": 1.5})

    resultado = FrankfurterFxClient(settings, session, http=http).get_rate(JUNIO_10)

    assert resultado["rate"] == Decimal("1.08")
    assert http.calls == 0
