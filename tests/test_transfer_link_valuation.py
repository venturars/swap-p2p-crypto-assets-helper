"""Valoración de movimientos (RF-45 y RF-46), tipo vigente (RF-13) y reglas sin campos manuales.

Cubre RF-45, RF-46 y RNF-06: EUR se valora a sí mismo, una stablecoin USD usa el EUR/USD de su
fecha (fuente y, si no hay, manual) y el resto se rechaza sin valor. El cliente real de Frankfurter se prueba con un ``http`` falso;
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
from crypto_manager.models import ExchangeRate, TransferLink, TransferLinkLeg
from crypto_manager.operations.errors import DomainError, ExternalError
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
    """RF-45 y RF-46: EUR vale por sí mismo con tipo 1, fuente ``eur`` y su fecha local."""
    valor = _valorar(
        session, settings, None, asset_code="EUR", amount=Decimal("60"), local_date=JUNIO_10
    )
    assert valor.eur_value == Decimal("60.00")
    assert valor.fx_rate_eur_usd == Decimal("1")
    assert valor.fx_rate_date == JUNIO_10
    assert valor.fx_source == "eur"
    assert valor.fx_provider is None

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

    assert valor.eur_value == Decimal("92.59")
    assert valor.fx_rate_eur_usd == Decimal("1.08")
    assert valor.fx_rate_date == JUNIO_10
    assert valor.fx_source == "frankfurter"
    assert valor.fx_provider == "ecb"


def test_stablecoin_sin_tipo_de_la_fecha_rechaza_con_sin_tipo_eur(
    session: Session, settings: Settings
) -> None:
    """RF-46: sin tipo para la fecha no se inventa ninguno; la valoración se rechaza."""
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({}),
            asset_code="USDC_BASE",
            amount=Decimal("100"),
            local_date=JUNIO_10,
        )

    assert exc.value.code == "SIN_TIPO_EUR"
    assert "cuaderno de carteras" in exc.value.message


def test_tipo_manual_de_la_fecha_sustituye_a_la_fuente_caida(
    session: Session, settings: Settings
) -> None:
    """RF-46: si la fuente no responde, se usa el tipo manual de esa fecha, con fuente manual."""
    session.add(
        ExchangeRate(
            rate_date=JUNIO_10,
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.0800"),
            source="manual",
            provider=None,
            fetched_at=_ahora(),
        )
    )
    session.flush()

    valor = _valorar(
        session,
        settings,
        _FuenteFija({}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
    )

    assert valor.eur_value == Decimal("92.59")
    assert valor.fx_rate_eur_usd == Decimal("1.0800")
    assert valor.fx_rate_date == JUNIO_10
    assert valor.fx_source == "manual"
    assert valor.fx_provider is None


def test_tipo_no_positivo_de_la_fuente_rechaza_con_sin_tipo_eur(
    session: Session, settings: Settings
) -> None:
    """Un tipo que redondea a cero no sirve para valorar: la operación se rechaza."""
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({JUNIO_10: ("0.00001", JUNIO_10)}),
            asset_code="USDC_BASE",
            amount=Decimal("100"),
            local_date=JUNIO_10,
        )

    assert exc.value.code == "SIN_TIPO_EUR"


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
def test_cripto_que_no_es_stablecoin_se_rechaza_aunque_haya_tipo(
    session: Session, settings: Settings, asset_code: str
) -> None:
    """RF-46: otro activo se rechaza con ACTIVO_SIN_VALOR_EUR; no hay precio manual que lo complete."""
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
            asset_code=asset_code,
            amount=Decimal("50"),
            local_date=JUNIO_10,
        )

    assert exc.value.code == "ACTIVO_SIN_VALOR_EUR"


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


def test_sin_tipo_rechaza_el_alta_sin_escribir_y_se_acepta_con_el_tipo(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-45 y RF-46: sin tipo, el alta falla con SIN_TIPO_EUR que nombra el movimiento y no
    deja nada escrito; con el tipo fijado, el mismo alta se guarda valorada."""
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
    datos = enlace(
        entrada=movimiento_enlace("bank", entrada.id),
        salida=movimiento_enlace("chain", salida.id),
    )

    with pytest.raises(DomainError) as exc:
        servicio.create_link(datos)
    assert exc.value.code == "SIN_TIPO_EUR"
    assert "movimiento on-chain" in exc.value.message
    assert "USDC_BASE" in exc.value.message
    assert "red 8453" in exc.value.message
    assert session.scalars(select(TransferLink)).all() == []
    assert session.scalars(select(TransferLinkLeg)).all() == []

    instalar_tipos({JUNIO_10: ("1.10", JUNIO_10)})
    link = servicio.create_link(datos)

    assert link["status"] == "ok"
    valorada = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert valorada["fx_source"] == "frankfurter"
    assert valorada["eur_value"] == Decimal("45.45")
    assert valorada["fx_rate_date"] == JUNIO_10
    assert link["profit_eur"] == Decimal("14.55")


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


def test_tipo_vigente_siempre_consulta_la_red_y_no_cae_a_la_cache(
    session: Session, settings: Settings
) -> None:
    """RF-13 (decisión del titular): la fuente manda; sin red se falla, sin usar la caché."""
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
    with pytest.raises(ExternalError):
        FrankfurterFxClient(settings, session, http=sin_red_http).get_rate(base="EUR", quote="USD")
    assert sin_red_http.calls == 1


def test_tipo_vigente_sin_red_y_sin_cache_lanza_error(session: Session, settings: Settings) -> None:
    cliente = FrankfurterFxClient(settings, session, http=_Http(error=True))
    with pytest.raises(ExternalError):
        cliente.get_rate(base="EUR", quote="USD")


def test_tipo_con_fecha_consulta_siempre_la_fuente(session: Session, settings: Settings) -> None:
    """RF-13 (decisión del titular): con fecha también se consulta la fuente aunque haya caché."""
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
    http = _Http({"date": "2026-06-10", "rate": 1.08})

    resultado = FrankfurterFxClient(settings, session, http=http).get_rate(JUNIO_10)

    assert resultado["rate"] == Decimal("1.08")
    assert resultado["cached"] is False
    assert http.calls == 1
    assert len(session.scalars(select(ExchangeRate)).all()) == 1


def test_valoracion_sin_red_no_usa_la_cache_y_rechaza(session: Session, settings: Settings) -> None:
    """Decisión del titular: con la fila de caché de la fecha, sin red no hay valoración."""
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

    with pytest.raises(DomainError) as exc:
        value_leg(
            session,
            settings,
            asset_code="USDC_BASE",
            amount=Decimal("100"),
            local_date=JUNIO_10,
            fx_client=FrankfurterFxClient(settings, session, http=_Http(error=True)),
        )

    assert exc.value.code == "SIN_TIPO_EUR"


def test_sabado_sin_red_usa_el_manual_del_viernes_con_su_fecha_efectiva(
    session: Session, settings: Settings
) -> None:
    """Fin de semana: sin red, el manual explícito de un día anterior con tipo cubre el sábado
    y el movimiento guarda la fecha efectiva del manual (el último día con tipo)."""
    session.add(
        ExchangeRate(
            rate_date=JUNIO_12,
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.0900"),
            source="manual",
            provider=None,
            fetched_at=_ahora(),
        )
    )
    session.flush()

    valor = value_leg(
        session,
        settings,
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_13,
        fx_client=FrankfurterFxClient(settings, session, http=_Http(error=True)),
    )

    assert valor.fx_source == "manual"
    assert valor.fx_rate_date == JUNIO_12
    assert valor.eur_value == Decimal("91.74")


def test_eur_usd_sin_red_y_sin_manual_devuelve_none(session: Session, settings: Settings) -> None:
    session.add(
        ExchangeRate(
            rate_date=JUNIO_12,
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.08"),
            source="frankfurter",
            provider="ecb",
            fetched_at=_ahora(),
        )
    )
    session.flush()

    assert (
        eur_usd_for_date(
            session,
            settings,
            JUNIO_13,
            FrankfurterFxClient(settings, session, http=_Http(error=True)),
        )
        is None
    )
