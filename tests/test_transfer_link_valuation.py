"""Valoración de patas (RF-04), tipo vigente (RF-13) y validaciones de tipos manuales.

Cubre los escenarios 5, 6, 14, 15 y 16 de la spec y los casos CB-08, CB-09, CB-10 y CB-17. El
cliente real de Frankfurter se prueba con un ``http`` falso; ninguna prueba sale a la red.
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
    enlace,
    fijar_tipos,
    pata,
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
from crypto_manager.models import ExchangeRate, TransferLink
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


def _valorar(session: Session, settings: Settings, fuente: Any, **kwargs: Any) -> Any:
    return value_leg(session, settings, fx_client=fuente, **kwargs)


# ----- funciones puras y casos del valor de cada pata ----------------------------------------


def test_usd_amount_to_eur_redondea_a_centimos_medio_hacia_arriba() -> None:
    assert usd_amount_to_eur(Decimal("100"), Decimal("1.08")) == Decimal("92.59")
    assert usd_amount_to_eur(Decimal("0.125"), Decimal("1")) == Decimal("0.13")


def test_stablecoins_del_catalogo_y_no_stablecoins(session: Session, settings: Settings) -> None:
    codigos = usd_stablecoin_codes(session, settings)
    assert {"USDC_BASE", "USDC_POLYGON"} <= codigos
    assert "TKN_BASE" not in codigos


def test_pata_en_eur_vale_su_importe(session: Session, settings: Settings) -> None:
    valor = _valorar(
        session, settings, None, asset_code="EUR", amount=Decimal("60"), local_date=JUNIO_10
    )
    assert valor.eur_value == Decimal("60.00")
    assert valor.fx_source == "eur"
    assert valor.valuation_status == "ok"


def test_tipo_manual_no_aplica_a_una_pata_en_eur(session: Session, settings: Settings) -> None:
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            None,
            asset_code="EUR",
            amount=Decimal("1"),
            local_date=JUNIO_10,
            manual_fx_rate=Decimal("1.1"),
        )
    assert exc.value.code == "TIPO_MANUAL_NO_APLICA"


def test_sin_tipo_queda_pendiente_y_acepta_manual(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 5, con la fuente sin red: pata pendiente; luego, el tipo manual la valora."""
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
        enlace(entrada=pata("bank", entrada.id, "60.00"), salida=pata("chain", salida.id, "50"))
    )
    assert link["status"] == "pendiente"
    assert link["profit_eur"] is None
    pendiente = next(leg for leg in link["legs"] if leg["side"] == "outgoing")
    assert pendiente["valuation_status"] == "pending"

    corregido = servicio.update_link(
        link["id"],
        enlace(
            entrada=pata("bank", entrada.id, "60.00"),
            salida=pata("chain", salida.id, "50", tipo="1.10"),
        ),
    )

    assert corregido["status"] == "ok"
    assert corregido["profit_eur"] == Decimal("14.55")
    manual = next(leg for leg in corregido["legs"] if leg["side"] == "outgoing")
    assert manual["fx_source"] == "manual"
    assert manual["eur_value"] == Decimal("45.45")
    assert manual["fx_rate_date"] == JUNIO_10


def test_manual_en_stablecoin_con_fuente_que_ofrece_tipo_se_rechaza(
    session: Session, settings: Settings
) -> None:
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
            asset_code="USDC_BASE",
            amount=Decimal("50"),
            local_date=JUNIO_10,
            manual_fx_rate=Decimal("1.10"),
        )
    assert exc.value.code == "TIPO_MANUAL_NO_NECESARIO"


def test_fecha_efectiva_de_fin_de_semana_viene_de_la_fuente(
    session: Session, settings: Settings
) -> None:
    """Escenario 6: el sábado la fuente devuelve el viernes y la pata guarda esa fecha."""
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


def test_precio_usd_manual_convierte_con_eur_usd_de_la_fecha(
    session: Session, settings: Settings
) -> None:
    """Escenario 15: 50 unidades a 2,00 USD con EUR/USD 1,08 valen 92,59 EUR."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
        asset_code="TKN_BASE",
        amount=Decimal("50"),
        local_date=JUNIO_10,
        manual_usd_price=Decimal("2.00"),
    )

    assert valor.valuation_status == "ok"
    assert valor.eur_value == Decimal("92.59")
    assert valor.usd_price == Decimal("2.00")
    assert valor.fx_rate_eur_usd == Decimal("1.08")
    assert valor.fx_rate_date == JUNIO_10
    assert valor.fx_source == "manual"
    assert valor.fx_provider == "ecb"


def test_precio_manual_sin_eur_usd_queda_pendiente(session: Session, settings: Settings) -> None:
    """Escenario 16: sin EUR/USD para la fecha no se inventa tipo; la pata queda pendiente."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({}),
        asset_code="TKN_BASE",
        amount=Decimal("50"),
        local_date=JUNIO_10,
        manual_usd_price=Decimal("2.00"),
    )

    assert valor.valuation_status == "pending"
    assert valor.eur_value is None
    assert valor.fx_rate_eur_usd is None
    assert valor.usd_price == Decimal("2.00")


def test_cripto_sin_precio_manual_queda_pendiente(session: Session, settings: Settings) -> None:
    """CB-10: sin precio manual, la cripto que no es stablecoin queda pendiente."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
        asset_code="TKN_BASE",
        amount=Decimal("50"),
        local_date=JUNIO_10,
    )
    assert valor.valuation_status == "pending"
    assert valor.eur_value is None


def test_stablecoin_con_manual_sin_fuente_usa_fecha_del_movimiento(
    session: Session, settings: Settings
) -> None:
    valor = _valorar(
        session,
        settings,
        _FuenteFija({}),
        asset_code="USDC_BASE",
        amount=Decimal("50"),
        local_date=JUNIO_10,
        manual_fx_rate=Decimal("1.10"),
    )

    assert valor.eur_value == Decimal("45.45")
    assert valor.fx_source == "manual"
    assert valor.fx_rate_date == JUNIO_10


@pytest.mark.parametrize(
    "asset, kwargs",
    [
        ("TKN_BASE", {"manual_fx_rate": Decimal("1.1")}),
        ("USDC_BASE", {"manual_usd_price": Decimal("1.0")}),
    ],
)
def test_manual_que_no_corresponde_a_la_pata_se_rechaza(
    session: Session, settings: Settings, asset: str, kwargs: dict[str, Decimal]
) -> None:
    """CB-17: un tipo EUR/USD en cripto no USD, o un precio USD en stablecoin, se rechazan."""
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
            asset_code=asset,
            amount=Decimal("1"),
            local_date=JUNIO_10,
            **kwargs,
        )
    assert exc.value.code == "TIPO_MANUAL_NO_APLICA"


def test_fuente_manual_sin_fila_queda_pendiente_sin_excepcion(
    session: Session, settings: Settings
) -> None:
    """CB-08: con FX_RATE_SOURCE=manual y sin fila en exchange_rates, la pata queda pendiente."""
    cfg = settings.model_copy(update={"fx_rate_source": "manual"})

    valor = value_leg(
        session, cfg, asset_code="USDC_BASE", amount=Decimal("50"), local_date=JUNIO_10
    )

    assert valor.valuation_status == "pending"
    assert eur_usd_for_date(session, cfg, JUNIO_10) is None


def test_tipo_manual_cero_o_negativo_o_float_se_rechaza_en_el_esquema() -> None:
    """CB-09: el tipo y el precio manuales son Decimal mayor que cero."""
    with pytest.raises(ValidationError):
        LinkLegInput(
            source_kind="bank", source_id=1, amount=Decimal("1"), manual_fx_rate=Decimal("0")
        )
    with pytest.raises(ValidationError):
        LinkLegInput(
            source_kind="chain", source_id=1, amount=Decimal("1"), manual_usd_price=Decimal("-2")
        )
    with pytest.raises(ValidationError):
        LinkLegInput(source_kind="chain", source_id=1, amount=Decimal("1"), manual_usd_price=2.0)  # type: ignore[arg-type]


def _ahora() -> Any:
    from datetime import UTC, datetime

    return datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def test_precio_usd_manual_se_redondea_a_cuatro_decimales_antes_de_valorar(
    session: Session, settings: Settings
) -> None:
    """RF-26: 1,23455 USD se usa como 1,2346; 1000 unidades a 1,08 valen 1143,15 EUR."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({JUNIO_10: ("1.08", JUNIO_10)}),
        asset_code="TKN_BASE",
        amount=Decimal("1000"),
        local_date=JUNIO_10,
        manual_usd_price=Decimal("1.23455"),
    )

    assert valor.usd_price == Decimal("1.2346")
    assert valor.eur_value == Decimal("1143.15")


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


def test_tipo_manual_se_redondea_a_cuatro_decimales(session: Session, settings: Settings) -> None:
    """RF-26: el tipo manual 1,08559 se guarda como 1,0856 y el valor EUR sigue a céntimos."""
    valor = _valorar(
        session,
        settings,
        _FuenteFija({}),
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
        manual_fx_rate=Decimal("1.08559"),
    )

    assert valor.fx_rate_eur_usd == Decimal("1.0856")
    assert valor.eur_value == Decimal("92.11")


def test_pata_en_eur_redondea_su_valor_a_centimos_medio_hacia_arriba(
    session: Session, settings: Settings
) -> None:
    """RF-26: el importe EUR de una pata sigue a céntimos con ROUND_HALF_UP."""
    valor = _valorar(
        session, settings, None, asset_code="EUR", amount=Decimal("0.125"), local_date=JUNIO_10
    )

    assert valor.eur_value == Decimal("0.13")


@pytest.mark.parametrize(
    "asset, kwargs",
    [
        ("USDC_BASE", {"manual_fx_rate": Decimal("0.00001")}),
        ("TKN_BASE", {"manual_usd_price": Decimal("0.00004")}),
    ],
)
def test_valor_que_redondea_a_cero_se_rechaza_como_no_positivo(
    session: Session, settings: Settings, asset: str, kwargs: dict[str, Decimal]
) -> None:
    """RF-26: un tipo o precio que da cero tras redondear falla con VALOR_NO_POSITIVO."""
    with pytest.raises(DomainError) as exc:
        _valorar(
            session,
            settings,
            _FuenteFija({}),
            asset_code=asset,
            amount=Decimal("1"),
            local_date=JUNIO_10,
            **kwargs,
        )
    assert exc.value.code == "VALOR_NO_POSITIVO"


def test_enlace_con_tipo_que_redondea_a_cero_no_se_crea(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-26: el servicio rechaza el enlace y no deja ninguna valoración guardada."""
    instalar_tipos({})
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="50",
        direccion="outgoing",
    )
    entrada = banco(session, dia=JUNIO_10, importe="50.00", direccion="incoming")
    session.commit()

    with pytest.raises(DomainError) as exc:
        TransferLinkService(session, settings).create_link(
            enlace(
                entrada=pata("bank", entrada.id, "50.00"),
                salida=pata("chain", salida.id, "50", tipo="0.00001"),
            )
        )

    assert exc.value.code == "VALOR_NO_POSITIVO"
    session.rollback()
    assert session.scalars(select(TransferLink)).all() == []
