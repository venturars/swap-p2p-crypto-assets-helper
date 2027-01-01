"""Precios cripto y cambio orientativo (`accounting/prices.py`): fórmula, sentidos, cotas
y errores de la API.

La comisión se calcula en euros sobre el valor EUR de la entrada (`commission_eur`, RF-02) y la
salida neta la descuenta en euros antes de convertir (RF-03); `quote_change` expone además el
`amount` introducido y los símbolos normalizados (RF-05). Cada valoración va acompañada de su
fuente (`from_source`, `to_source`) sin cambiar las cifras ni añadir peticiones.

Todo se prueba con dobles de `http` controlados: ninguna llamada sale a la red. El tipo EUR/USD
viene del cliente Frankfurter existente y los precios cripto del cliente CoinGecko nuevo. Las
cifras se comparan carácter a carácter porque la spec fija la fórmula: comisión = importe ×
precio_EUR_origen × pct y salida = (importe × precio_EUR_origen − comisión) / precio_EUR_destino,
en ambos sentidos y también cripto a cripto.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
import requests
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.accounting.prices import (
    SOURCE_COINGECKO,
    SOURCE_FX,
    CoinGeckoPriceClient,
    asset_eur_quote,
    asset_price_eur,
    quote_change,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate
from crypto_manager.operations.errors import DomainError, ExternalError


class _Respuesta:
    """Respuesta fija de `requests`: payload y estado, con `raise_for_status` como el original."""

    def __init__(self, payload: object, status: int = 200) -> None:
        self._payload = payload
        self.status = status

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise requests.HTTPError(f"HTTP {self.status}")

    def json(self) -> object:
        return self._payload


class _Http:
    """Doble de `requests.Session`: sirve una cola de respuestas y registra cada llamada."""

    def __init__(self, *respuestas: object) -> None:
        self._cola = list(respuestas)
        self.calls: list[tuple[str, dict[str, str] | None, object]] = []

    def get(
        self, url: str, params: dict[str, str] | None = None, timeout: object = None
    ) -> _Respuesta:
        self.calls.append((url, params, timeout))
        if not self._cola:
            raise AssertionError(f"el doble de http no tiene más respuestas para {url}")
        siguiente = self._cola.pop(0)
        if isinstance(siguiente, Exception):
            raise siguiente
        assert isinstance(siguiente, _Respuesta)
        return siguiente


FX_TIPO = "1.25"
ETH_EUR = "3000"
FX_OK = _Respuesta({"rate": FX_TIPO, "date": date(2026, 6, 10).isoformat()})
ETH_OK = _Respuesta({"ethereum": {"eur": ETH_EUR}})


def _fx(settings: Settings, *respuestas: object) -> tuple[FrankfurterFxClient, _Http]:
    http = _Http(*(respuestas or [FX_OK]))
    return FrankfurterFxClient(settings, http=http), http


def _cg(settings: Settings, *respuestas: object) -> tuple[CoinGeckoPriceClient, _Http]:
    http = _Http(*(respuestas or [ETH_OK]))
    return CoinGeckoPriceClient(settings, http=http), http


def test_get_price_consulta_id_y_divisa_con_timeout_fijo(settings: Settings) -> None:
    """RF-12: la consulta a CoinGecko envía solo el identificador de activo y la divisa."""
    client, http = _cg(settings, _Respuesta({"ethereum": {"eur": "3000.12345"}}))

    price = client.get_price("eth", vs="eur")

    assert price == Decimal("3000.1235")
    assert len(http.calls) == 1
    url, params, timeout = http.calls[0]
    assert url == "https://api.coingecko.com/api/v3/simple/price"
    assert params is not None and set(params) == {"ids", "vs_currencies"}
    assert params["ids"] == "ethereum" and params["vs_currencies"] == "eur"
    assert timeout == 15


def test_activo_sin_id_lanza_activo_sin_precio(settings: Settings) -> None:
    """Símbolo sin mapeo → DomainError ACTIVO_SIN_PRECIO, sin llamar a la API."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings)

    with pytest.raises(DomainError) as info:
        asset_price_eur("XRP", settings=settings, fx=fx, coingecko=coingecko)
    assert info.value.code == "ACTIVO_SIN_PRECIO"

    with pytest.raises(DomainError) as info:
        quote_change(Decimal("50"), "EUR", "XRP", settings=settings, fx=fx, coingecko=coingecko)
    assert info.value.code == "ACTIVO_SIN_PRECIO"
    assert fx_http.calls == []
    assert cg_http.calls == []


@pytest.mark.parametrize(
    ("caso", "respuesta"),
    [
        ("red", requests.ConnectionError("sin conexión")),
        ("http_error", _Respuesta({}, status=500)),
        ("payload_vacio", _Respuesta({})),
        ("sin_precio", _Respuesta({"ethereum": {}})),
        ("precio_nulo", _Respuesta({"ethereum": {"eur": None}})),
        ("precio_no_positivo", _Respuesta({"ethereum": {"eur": "-2"}})),
        ("precio_cero", _Respuesta({"ethereum": {"eur": 0}})),
        ("redondea_a_cero", _Respuesta({"ethereum": {"eur": "0.00004"}})),
        ("precio_texto", _Respuesta({"ethereum": {"eur": "sin precio"}})),
    ],
)
def test_fallo_de_api_lanza_error_externo_sin_resultado(
    settings: Settings, caso: str, respuesta: object
) -> None:
    """Fallo de red, HTTP o payload no usable → ExternalError, sin resultado."""
    fx, _ = _fx(settings)
    coingecko, cg_http = _cg(settings, respuesta)

    with pytest.raises(ExternalError):
        quote_change(Decimal("100"), "EUR", "ETH", settings=settings, fx=fx, coingecko=coingecko)
    assert len(cg_http.calls) == 1, f"el caso {caso} debe fallar contra la API, no antes"


def test_cambio_eur_a_stablecoin_descuenta_comision_en_eur(settings: Settings) -> None:
    """Escenario 2: EUR→USDC con tipo 1,25 y comisión 2,5 %: 2,500000 EUR y 121,875000 USDC."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings)

    result = quote_change(
        Decimal("100"), "EUR", "USDC", settings=settings, fx=fx, coingecko=coingecko
    )

    claves_numericas = ("amount", "commission_eur", "net_asset", "commission_pct", "rate")
    esperado = {
        "amount": Decimal("100"),
        "commission_eur": Decimal("2.500000"),
        "net_asset": Decimal("121.875000"),
        "commission_pct": Decimal("0.025"),
        "rate": Decimal("1.250000"),
    }
    assert set(result) == {
        *claves_numericas,
        "from_symbol",
        "to_symbol",
        "from_source",
        "to_source",
    }
    for clave, valor in esperado.items():
        assert isinstance(result[clave], Decimal), clave
        assert result[clave] == valor, clave
    assert result["from_symbol"] == "EUR"
    assert result["to_symbol"] == "USDC"
    assert result["from_source"] is None
    assert result["to_source"] == SOURCE_FX
    # La stablecoin USD se valora por el tipo EUR/USD, no por CoinGecko.
    assert len(fx_http.calls) == 1
    assert cg_http.calls == []
    # RF-03: el neto equivale a entrada × tipo × (1 − comisión), descontando la comisión en EUR.
    bruto = Decimal("100") * result["rate"]
    equivalente = (bruto * (Decimal(1) - result["commission_pct"])).quantize(Decimal("0.000001"))
    assert result["net_asset"] == equivalente


def test_comision_distinta_recalcula_el_neto_en_eur(settings: Settings) -> None:
    """Escenario 3 y CB-03: la comisión recalcula el neto; con 0 equivale a la entrada."""
    fx, _ = _fx(settings, FX_OK, FX_OK, FX_OK)
    coingecko, _ = _cg(settings)

    por_defecto = quote_change(
        Decimal("100"), "EUR", "USDC", settings=settings, fx=fx, coingecko=coingecko
    )
    con_diez = quote_change(
        Decimal("100"), "EUR", "USDC", Decimal("0.1"), settings=settings, fx=fx, coingecko=coingecko
    )
    sin_comision = quote_change(
        Decimal("100"), "EUR", "USDC", Decimal("0"), settings=settings, fx=fx, coingecko=coingecko
    )

    assert con_diez["commission_eur"] == Decimal("10.000000")
    assert con_diez["net_asset"] == Decimal("112.500000")
    assert con_diez["commission_pct"] == Decimal("0.1")
    assert sin_comision["commission_eur"] == Decimal("0.000000")
    assert sin_comision["net_asset"] == Decimal("125.000000")
    assert con_diez["rate"] == por_defecto["rate"]
    assert con_diez["net_asset"] != por_defecto["net_asset"]


def test_comision_en_eur_en_los_otros_sentidos(settings: Settings) -> None:
    """Escenarios 3 y 4: cripto→EUR, EUR→cripto y cripto→cripto: comisión siempre en euros."""
    fx, _ = _fx(settings)

    coingecko, _ = _cg(settings, ETH_OK)
    salida = quote_change(Decimal("2"), "ETH", "EUR", settings=settings, fx=fx, coingecko=coingecko)
    claves_numericas = ("amount", "commission_eur", "net_asset", "commission_pct", "rate")
    esperado = {
        "amount": Decimal("2"),
        "commission_eur": Decimal("150.000000"),
        "net_asset": Decimal("5850.000000"),
        "commission_pct": Decimal("0.025"),
        "rate": Decimal("3000.000000"),
    }
    assert set(salida) == {
        *claves_numericas,
        "from_symbol",
        "to_symbol",
        "from_source",
        "to_source",
    }
    for clave, valor in esperado.items():
        assert isinstance(salida[clave], Decimal), clave
        assert salida[clave] == valor, clave
    assert salida["from_symbol"] == "ETH"
    assert salida["to_symbol"] == "EUR"
    assert salida["from_source"] == SOURCE_COINGECKO
    assert salida["to_source"] is None

    coingecko, _ = _cg(settings, ETH_OK)
    entrada = quote_change(
        Decimal("3000"), "EUR", "ETH", settings=settings, fx=fx, coingecko=coingecko
    )
    assert entrada["commission_eur"] == Decimal("75.000000")
    assert entrada["net_asset"] == Decimal("0.975000")

    # Cripto a cripto: la comisión es el 2,5 % del valor EUR de la entrada, nunca unidades de POL.
    coingecko, cg_http = _cg(
        settings, ETH_OK, _Respuesta({"polygon-ecosystem-token": {"eur": "1.2"}})
    )
    par = quote_change(Decimal("1"), "ETH", "POL", settings=settings, fx=fx, coingecko=coingecko)
    assert par["commission_eur"] == Decimal("75.000000")
    assert par["net_asset"] == Decimal("2437.500000")
    assert par["from_symbol"] == "ETH" and par["to_symbol"] == "POL"
    ids_consultados = [call[1]["ids"] for call in cg_http.calls if call[1] is not None]
    assert ids_consultados == ["ethereum", "polygon-ecosystem-token"]


@pytest.mark.parametrize(
    "importe",
    [Decimal("0"), Decimal("-10"), 100.0, "100"],
    ids=["cero", "negativo", "float", "texto"],
)
def test_importe_no_positivo_rechazado(settings: Settings, importe: object) -> None:
    """CB-05 y RNF-01: no positivo, texto o `float` → DomainError, sin cotización ni resultado."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings)

    with pytest.raises(DomainError):
        quote_change(importe, "EUR", "ETH", settings=settings, fx=fx, coingecko=coingecko)  # type: ignore[arg-type]
    assert fx_http.calls == []
    assert cg_http.calls == []


def test_importe_con_decimales_se_devuelve_exacto(settings: Settings) -> None:
    """CB-01: «100.50» llega al resultado sin redondear; comisión y neto sobre ese importe exacto."""
    fx, _ = _fx(settings)
    coingecko, _ = _cg(settings)

    result = quote_change(
        Decimal("100.50"), "EUR", "USDC", settings=settings, fx=fx, coingecko=coingecko
    )

    assert result["amount"] == Decimal("100.50")
    assert str(result["amount"]) == "100.50"
    assert result["commission_eur"] == Decimal("2.512500")
    assert result["net_asset"] == Decimal("122.484375")


@pytest.mark.parametrize("comision", [Decimal("1"), Decimal("-0.01"), Decimal("1.5")])
def test_comision_fuera_de_rango_rechazada(settings: Settings, comision: Decimal) -> None:
    """Comisión fuera de [0, 1) → DomainError de `resolve_commission_pct`, sin resultado."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings)

    with pytest.raises(DomainError):
        quote_change(
            Decimal("100"), "EUR", "USDC", comision, settings=settings, fx=fx, coingecko=coingecko
        )
    assert fx_http.calls == []
    assert cg_http.calls == []


def test_asset_price_eur_reparte_rutas(settings: Settings) -> None:
    """EUR vale 1; USD y stablecoins van por Frankfurter; el resto, por CoinGecko."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings, ETH_OK)

    assert asset_price_eur("EUR", settings=settings, fx=fx, coingecko=coingecko) == Decimal(1)
    assert fx_http.calls == [] and cg_http.calls == []

    usdc = asset_price_eur("USDC", settings=settings, fx=fx, coingecko=coingecko)
    assert usdc == Decimal(1) / Decimal(FX_TIPO)
    assert len(fx_http.calls) == 1 and cg_http.calls == []

    assert asset_price_eur("ETH", settings=settings, fx=fx, coingecko=coingecko) == Decimal(ETH_EUR)
    assert len(cg_http.calls) == 1


def test_asset_eur_quote_devuelve_valor_y_fuente(settings: Settings) -> None:
    """RF-05: `asset_eur_quote` devuelve el valor en EUR y la fuente de cada regla de ruta."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings, ETH_OK)

    assert asset_eur_quote("EUR", settings=settings, fx=fx, coingecko=coingecko) == (
        Decimal(1),
        None,
    )
    assert fx_http.calls == [] and cg_http.calls == []

    usdc, fuente = asset_eur_quote("USDC", settings=settings, fx=fx, coingecko=coingecko)
    assert usdc == Decimal(1) / Decimal(FX_TIPO)
    assert fuente == SOURCE_FX
    assert len(fx_http.calls) == 1 and cg_http.calls == []

    eth, fuente = asset_eur_quote("ETH", settings=settings, fx=fx, coingecko=coingecko)
    assert eth == Decimal(ETH_EUR)
    assert fuente == SOURCE_COINGECKO
    assert len(cg_http.calls) == 1


@pytest.mark.parametrize(
    ("desde", "hasta", "esperado", "llamadas"),
    [
        ("EUR", "USDC", (None, SOURCE_FX), (1, 0)),
        ("ETH", "EUR", (SOURCE_COINGECKO, None), (0, 1)),
        ("ETH", "USDC", (SOURCE_COINGECKO, SOURCE_FX), (1, 1)),
    ],
    ids=["eur_a_usdc", "eth_a_eur", "eth_a_usdc"],
)
def test_quote_change_expone_fuente_por_pata(
    settings: Settings, session, desde: str, hasta: str, esperado: tuple, llamadas: tuple
) -> None:
    """`from_source` y `to_source` por pata, cifras `Decimal` y cero escrituras."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings, ETH_OK)

    result = quote_change(
        Decimal("100"), desde, hasta, settings=settings, fx=fx, coingecko=coingecko
    )

    assert (result["from_source"], result["to_source"]) == esperado
    for clave in ("amount", "commission_eur", "net_asset", "commission_pct", "rate"):
        assert isinstance(result[clave], Decimal), clave
    # RF-09: sin consultas nuevas: cada pata usa su fuente de siempre, ninguna se persiste.
    assert (len(fx_http.calls), len(cg_http.calls)) == llamadas
    assert session.scalar(select(func.count(ExchangeRate.id))) == 0


def test_eur_a_eur_sin_fuente_externa(settings: Settings) -> None:
    """CB-02: patas EUR↔EUR → tipo 1 con par EUR/EUR, fuentes nulas y ninguna consulta."""
    fx, fx_http = _fx(settings)
    coingecko, cg_http = _cg(settings, ETH_OK)

    result = quote_change(
        Decimal("50"), "EUR", "EUR", settings=settings, fx=fx, coingecko=coingecko
    )

    assert result["rate"] == Decimal("1.000000")
    assert result["from_symbol"] == "EUR" and result["to_symbol"] == "EUR"
    assert result["from_source"] is None
    assert result["to_source"] is None
    assert result["amount"] == Decimal("50")
    assert result["commission_eur"] == Decimal("1.250000")
    assert result["net_asset"] == Decimal("48.750000")
    assert fx_http.calls == [] and cg_http.calls == []


def test_quote_change_no_escribe_en_base_de_datos(settings: Settings, session) -> None:
    """RF-09: la consulta del calculador no crea filas en `exchange_rates` (clientes sin Session)."""
    fx, _ = _fx(settings)
    coingecko, _ = _cg(settings, ETH_OK)

    quote_change(Decimal("100"), "EUR", "USDC", settings=settings, fx=fx, coingecko=coingecko)
    quote_change(Decimal("1"), "ETH", "EUR", settings=settings, fx=fx, coingecko=coingecko)

    assert session.scalar(select(func.count(ExchangeRate.id))) == 0


def test_quote_change_usa_tipo_manual_sin_red(settings: Settings, session: Session) -> None:
    """Con `FX_RATE_SOURCE=manual`, la calculadora lee el tipo guardado sin llamar a la API."""
    cfg = settings.model_copy(update={"fx_rate_source": "manual"})
    session.add(
        ExchangeRate(
            rate_date=date(2026, 6, 10),
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.2500"),
            source="manual",
            fetched_at=datetime.now(UTC),
        )
    )
    session.commit()

    result = quote_change(Decimal("100"), "EUR", "USD", settings=cfg, session=session)

    assert result["commission_eur"] == Decimal("2.500000")
    assert result["net_asset"] == Decimal("121.875000")
    assert result["rate"] == Decimal("1.250000")
    assert result["from_source"] is None
    assert result["to_source"] == SOURCE_FX


def test_cliente_sin_sesion_contrato_rf03() -> None:
    """El contrato del cliente de CoinGecko no admite `Session`: no puede escribir en la base."""
    import inspect

    firma = inspect.signature(CoinGeckoPriceClient.__init__)
    assert "session" not in firma.parameters
    assert "http" in firma.parameters
