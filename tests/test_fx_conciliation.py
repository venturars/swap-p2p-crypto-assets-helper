"""Tipo manual EUR/USD y conciliación de tipos (RF-46 y RF-49).

Cubre el guardado del tipo manual (cuatro decimales, rechazo de valores no válidos y de
duplicados), el orden fuente-antes-que-manual en la valoración y la lista de movimientos
on-chain de stablecoin sin tipo para su fecha. Ninguna prueba sale a la red (``sin_red``).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
import requests
from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    bloquear_red,
    cachear_tipo,
    cadena,
    cartera,
    fijar_tipos,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient, save_manual_rate
from crypto_manager.accounting.valuation import value_leg
from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate
from crypto_manager.operations.errors import DomainError, ExternalError
from crypto_manager.operations.fx_conciliation import FxConciliationService

JUNIO_10 = date(2026, 6, 10)
JUNIO_11 = date(2026, 6, 11)
JUNIO_12 = date(2026, 6, 12)
JUNIO_13 = date(2026, 6, 13)  # sábado


class _FuenteConTipo:
    """Cliente de tipos que responde siempre con el tipo dado, con la fecha pedida."""

    def __init__(self, tipo: str) -> None:
        self.tipo = tipo

    def get_rate(
        self, rate_date: date | None = None, *, base: str = "EUR", quote: str = "USD"
    ) -> dict[str, Any]:
        return {
            "date": rate_date,
            "base": base,
            "quote": quote,
            "rate": Decimal(self.tipo),
            "source": "frankfurter",
            "provider": "ecb",
            "cached": False,
        }


def _codigo(exc: pytest.ExceptionInfo[DomainError]) -> str:
    return exc.value.code


def _filas_manual(session: Session, dia: date) -> list[ExchangeRate]:
    return list(
        session.scalars(
            select(ExchangeRate).where(
                ExchangeRate.rate_date == dia, ExchangeRate.source == "manual"
            )
        ).all()
    )


# ----- guardado del tipo manual ----------------------------------------------------------------


def test_tipo_manual_se_redondea_a_cuatro_decimales_y_no_tiene_proveedor(session: Session) -> None:
    fila = save_manual_rate(session, JUNIO_10, "1.085449")

    assert fila.rate == Decimal("1.0854")
    assert fila.source == "manual"
    assert fila.provider is None
    assert fila.base_currency == "EUR" and fila.quote_currency == "USD"
    assert fila.rate_date == JUNIO_10


def test_tipo_manual_redondea_medio_hacia_arriba(session: Session) -> None:
    fila = save_manual_rate(session, JUNIO_10, Decimal("1.08375"))

    assert fila.rate == Decimal("1.0838")


@pytest.mark.parametrize("tipo", ["0", "-1.08", "0.00001", "NaN", "Infinity", "no es numero"])
def test_tipo_manual_no_positivo_o_no_decimal_se_rechaza(session: Session, tipo: str) -> None:
    with pytest.raises(DomainError) as exc:
        save_manual_rate(session, JUNIO_10, tipo)

    assert _codigo(exc) == "TIPO_NO_VALIDO"
    assert _filas_manual(session, JUNIO_10) == []


def test_tipo_manual_float_se_rechaza(session: Session) -> None:
    with pytest.raises(DomainError) as exc:
        save_manual_rate(session, JUNIO_10, 1.08)  # type: ignore[arg-type]

    assert _codigo(exc) == "TIPO_NO_VALIDO"


def test_segundo_tipo_manual_de_la_misma_fecha_se_rechaza(session: Session) -> None:
    save_manual_rate(session, JUNIO_10, "1.0800")

    with pytest.raises(DomainError) as exc:
        save_manual_rate(session, JUNIO_10, "1.0900")

    assert _codigo(exc) == "TIPO_YA_EXISTE"
    assert [fila.rate for fila in _filas_manual(session, JUNIO_10)] == [Decimal("1.0800")]


def test_tipo_manual_no_sustituye_al_de_la_fuente_configurada(
    session: Session, settings: Settings
) -> None:
    """RF-46: con tipo de la fuente para la fecha, la valoración usa la fuente; el manual
    coexiste y solo entra si la fuente no responde."""
    cachear_tipo(session, JUNIO_10, "1.0800")
    save_manual_rate(session, JUNIO_10, "1.1000")

    valor = value_leg(
        session,
        settings,
        asset_code="USDC_BASE",
        amount=Decimal("100"),
        local_date=JUNIO_10,
        fx_client=_FuenteConTipo("1.0800"),
    )

    assert valor.fx_source == "frankfurter"
    assert valor.fx_rate_eur_usd == Decimal("1.0800")
    assert valor.eur_value == Decimal("92.59")


# ----- lista de conciliación ------------------------------------------------------------------


def test_lista_movimientos_on_chain_de_stablecoin_sin_tipo(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-49: confirmados, de cartera activa, en stablecoin USD y sin tipo para su fecha.

    La fuente no responde (``instalar_tipos({})``): no hay tipo ni en caché ni en la fuente.
    """
    instalar_tipos({})
    activa = cartera(session)
    tx_b = cadena(
        session, activa, code="USDC_BASE", dia=JUNIO_12, importe="9", direccion="outgoing"
    )
    tx_a = cadena(
        session, activa, code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming"
    )
    session.commit()

    filas = FxConciliationService(session, settings).missing_rate_movements()

    assert [(f["source_id"], f["local_date"]) for f in filas] == [
        (tx_a.id, JUNIO_10),
        (tx_b.id, JUNIO_12),
    ]
    primera = filas[0]
    assert primera["asset_code"] == "USDC_BASE"
    assert primera["direction"] == "incoming"
    assert primera["amount"] == Decimal("7")
    assert primera["chain_id"] == 8453


def test_movimiento_con_tipo_en_cache_o_manual_no_aparece(
    session: Session, settings: Settings
) -> None:
    activa = cartera(session)
    cadena(session, activa, code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming")
    cadena(session, activa, code="USDC_BASE", dia=JUNIO_11, importe="8", direccion="incoming")
    cachear_tipo(session, JUNIO_10, "1.08")
    save_manual_rate(session, JUNIO_11, "1.09")
    session.commit()

    assert FxConciliationService(session, settings).missing_rate_movements() == []


def test_excluye_no_stablecoin_inactivos_no_confirmados_y_revertidos(
    session: Session, settings: Settings
) -> None:
    """RF-49: solo stablecoin USD configurada, de cartera activa y confirmada sin revertir."""
    activa = cartera(session)
    inactiva = cartera(session, activa=False)
    cadena(
        session,
        activa,
        code="TKN_BASE",
        dia=JUNIO_10,
        importe="5",
        direccion="outgoing",
        simbolo="TKN",
    )
    cadena(session, inactiva, code="USDC_BASE", dia=JUNIO_10, importe="5", direccion="outgoing")
    cadena(
        session,
        activa,
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="5",
        direccion="outgoing",
        estado="pending",
    )
    cadena(
        session,
        activa,
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="5",
        direccion="outgoing",
        revertida=datetime(2026, 6, 11, tzinfo=UTC),
    )
    session.commit()

    assert FxConciliationService(session, settings).missing_rate_movements() == []


# ----- guardado desde la conciliación ---------------------------------------------------------


def test_guardar_tipo_quita_el_movimiento_de_la_lista(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    instalar_tipos({})
    activa = cartera(session)
    cadena(session, activa, code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming")
    session.commit()
    servicio = FxConciliationService(session, settings)
    assert len(servicio.missing_rate_movements()) == 1

    guardado = servicio.save_rate(JUNIO_10, "1.085449")

    assert guardado == {
        "date": JUNIO_10,
        "rate": Decimal("1.0854"),
        "source": "manual",
        "provider": None,
    }
    assert servicio.missing_rate_movements() == []


def test_guardar_tipo_repetido_o_no_valido_se_rechaza(session: Session, settings: Settings) -> None:
    servicio = FxConciliationService(session, settings)
    servicio.save_rate(JUNIO_10, "1.0800")

    with pytest.raises(DomainError) as repetido:
        servicio.save_rate(JUNIO_10, "1.0900")
    assert _codigo(repetido) == "TIPO_YA_EXISTE"

    with pytest.raises(DomainError) as no_valido:
        servicio.save_rate(JUNIO_11, "-1")
    assert _codigo(no_valido) == "TIPO_NO_VALIDO"


def test_servicio_de_conciliacion_no_importa_web3_ni_integraciones() -> None:
    """El servicio lee solo la base local: no importa Web3, blockchain ni banking."""
    import ast
    from pathlib import Path

    fuente = (
        Path(__file__).resolve().parents[1] / "src/crypto_manager/operations/fx_conciliation.py"
    )
    modulos: set[str] = set()
    for nodo in ast.walk(ast.parse(fuente.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.ImportFrom) and nodo.module:
            modulos.add(nodo.module)
        elif isinstance(nodo, ast.Import):
            modulos.update(alias.name for alias in nodo.names)
    prohibidos = ("web3", "crypto_manager.blockchain", "crypto_manager.banking")
    assert not [m for m in modulos if m.startswith(prohibidos)]


def test_sabado_con_tipo_del_viernes_no_aparece_en_la_conciliacion(
    session: Session, settings: Settings
) -> None:
    """Fin de semana: el tipo del último día publicado cubre el sábado (RF-49)."""
    activa = cartera(session)
    cadena(
        session, activa, code="USDC_BASE", dia=date(2026, 6, 13), importe="7", direccion="incoming"
    )
    cachear_tipo(session, date(2026, 6, 12), "1.08")
    session.commit()

    assert FxConciliationService(session, settings).missing_rate_movements() == []


# ----- consulta a la fuente por fecha efectiva (decisión del titular, ronda 3) ------------------


class _Respuesta:
    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return self._payload


class _Http:
    """``requests.Session`` falso: responde con la tabla por fecha pedida o falla de red."""

    def __init__(self, tabla: dict[date, tuple[str, date]]) -> None:
        self.tabla = tabla
        self.calls = 0

    def get(self, _url: str, *, params: dict[str, str], timeout: int) -> _Respuesta:
        self.calls += 1
        pedida = date.fromisoformat(params["date"])
        if pedida not in self.tabla:
            raise requests.ConnectionError("sin tipo ni red")
        tipo, efectiva = self.tabla[pedida]
        return _Respuesta({"date": efectiva.isoformat(), "rate": float(tipo)})


class _FuenteContada:
    """Cliente de tipos inyectado que cuenta las fechas consultadas y no tiene tipo."""

    def __init__(self) -> None:
        self.fechas: list[date | None] = []

    def get_rate(
        self, rate_date: date | None = None, *, base: str = "EUR", quote: str = "USD"
    ) -> dict[str, Any]:
        self.fechas.append(rate_date)
        raise ExternalError("sin tipo")


def test_fuente_que_responde_quita_el_movimiento_y_guarda_la_fecha_efectiva(
    session: Session, settings: Settings
) -> None:
    """RF-49: si la fuente tiene tipo para la fecha, el movimiento no aparece y el tipo queda en
    caché con su fecha efectiva."""
    cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming"
    )
    session.commit()
    http = _Http({JUNIO_10: ("1.08", JUNIO_10)})
    servicio = FxConciliationService(
        session, settings, fx_client=FrankfurterFxClient(settings, session, http=http)
    )

    reporte = servicio.missing_rate_report()

    assert reporte == {"rows": [], "source_errors": []}
    assert http.calls == 1
    guardado = session.scalars(select(ExchangeRate)).one()
    assert guardado.rate_date == JUNIO_10 and guardado.source == "frankfurter"


def test_sabado_resuelve_con_la_fecha_efectiva_de_la_fuente(
    session: Session, settings: Settings
) -> None:
    """Fin de semana: la fuente devuelve el viernes para el sábado; no hay segunda consulta."""
    cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_13, importe="7", direccion="incoming"
    )
    session.commit()
    http = _Http({JUNIO_13: ("1.08", JUNIO_12)})
    servicio = FxConciliationService(
        session, settings, fx_client=FrankfurterFxClient(settings, session, http=http)
    )

    assert servicio.missing_rate_movements() == []
    assert servicio.missing_rate_movements() == []
    assert http.calls == 1
    assert session.scalars(select(ExchangeRate)).one().rate_date == JUNIO_12


def test_fuente_caida_deja_el_movimiento_sin_inventar_tipo_y_avisa(
    session: Session, settings: Settings
) -> None:
    """Si la fuente no responde para una fecha, el movimiento sigue sin tipo y la fecha aparece
    en ``source_errors``; no se guarda ninguna fila."""
    cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming"
    )
    session.commit()
    http = _Http({})

    reporte = FxConciliationService(
        session, settings, fx_client=FrankfurterFxClient(settings, session, http=http)
    ).missing_rate_report()

    assert [fila["local_date"] for fila in reporte["rows"]] == [JUNIO_10]
    assert reporte["source_errors"] == ["2026-06-10"]
    assert session.scalars(select(ExchangeRate)).all() == []


def test_la_fuente_se_consulta_una_vez_por_fecha_distinta(
    session: Session, settings: Settings
) -> None:
    """Dos movimientos del mismo día consultan la fuente una sola vez, y ambos quedan en la lista
    con la fecha en ``source_errors``."""
    activa = cartera(session)
    cadena(session, activa, code="USDC_BASE", dia=JUNIO_10, importe="7", direccion="incoming")
    cadena(session, activa, code="USDC_BASE", dia=JUNIO_10, importe="8", direccion="outgoing")
    session.commit()
    fuente = _FuenteContada()

    reporte = FxConciliationService(session, settings, fx_client=fuente).missing_rate_report()

    assert fuente.fechas == [JUNIO_10]
    assert len(reporte["rows"]) == 2
    assert reporte["source_errors"] == ["2026-06-10"]


def test_tipo_manual_resuelve_sin_consultar_la_fuente(session: Session, settings: Settings) -> None:
    """Un tipo manual con fecha igual o anterior ya cubre el movimiento: ni lista ni red."""
    cadena(
        session, cartera(session), code="USDC_BASE", dia=JUNIO_13, importe="7", direccion="incoming"
    )
    save_manual_rate(session, JUNIO_12, "1.0800")
    session.commit()
    fuente = _FuenteContada()

    reporte = FxConciliationService(session, settings, fx_client=fuente).missing_rate_report()

    assert reporte == {"rows": [], "source_errors": []}
    assert fuente.fechas == []
