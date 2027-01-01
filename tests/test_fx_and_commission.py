"""Tipo de cambio Frankfurter/BCE y comisión global o por operación."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
import requests
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.accounting.prices import quote_change
from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate, Operation
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.schemas import OperationCreate


class FakeResponse:
    def __init__(self, payload: dict[str, object], status: int = 200) -> None:
        self._payload = payload
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> dict[str, object]:
        return self._payload


class _FxFijo:
    """Cliente de tipos con tipo EUR/USD fijo, sin red."""

    def __init__(self, rate: Decimal) -> None:
        self.rate = rate

    def get_rate(self, *_args: object, **_kwargs: object) -> dict[str, object]:
        return {"rate": self.rate}


class FakeHttp:
    def __init__(self, payload: dict[str, object] | None = None, error: bool = False) -> None:
        self.payload = payload or {
            "date": "2026-06-10",
            "base": "EUR",
            "quote": "USD",
            "rate": 1.1539,
        }
        self.error = error
        self.calls = 0

    def get(self, _url: str, *, params: dict[str, str], timeout: int) -> FakeResponse:
        self.calls += 1
        if self.error:
            raise requests.ConnectionError("sin red")
        return FakeResponse(self.payload)


def test_tipo_cambiose_guarda_en_exchange_rates_sin_reutilizarlo_como_sustituto(
    settings: Settings, session: Session
) -> None:
    http = FakeHttp()
    client = FrankfurterFxClient(settings, session, http=http)
    first = client.get_rate(date(2026, 6, 10))
    assert first["rate"] == Decimal("1.1539")
    assert isinstance(first["rate"], Decimal)
    assert first["source"] == "frankfurter" and first["provider"] == "ecb"
    assert first["cached"] is False
    second = client.get_rate(date(2026, 6, 10))
    assert second["cached"] is False and second["rate"] == first["rate"]
    assert http.calls == 2  # la fuente manda en cada consulta (RF-13)
    filas = session.scalars(select(ExchangeRate)).all()
    assert len(filas) == 1 and filas[0].rate_date == date(2026, 6, 10)


def test_sin_red_no_inventa_tipo_y_permite_manual(settings: Settings, session: Session) -> None:
    client = FrankfurterFxClient(settings, session, http=FakeHttp(error=True))
    with pytest.raises(ExternalError):
        client.get_rate(date(2026, 6, 10))
    assert session.scalars(select(ExchangeRate)).all() == []
    assert (
        quote_change(
            Decimal("100.00"), "EUR", "USD", settings=settings, fx=_FxFijo(Decimal("1.1539"))
        )["net_asset"]
        > 0
    )


def test_fuente_manual_solo_lee_exchange_rates_sin_red(
    settings: Settings, session: Session
) -> None:
    """FX_RATE_SOURCE=manual usa la fila de exchange_rates y no hace llamadas HTTP."""
    cfg = settings.model_copy(update={"fx_rate_source": "manual"})
    session.add(
        ExchangeRate(
            rate_date=date(2026, 6, 10),
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.1539"),
            source="manual",
            provider="manual",
            fetched_at=datetime(2026, 6, 10, tzinfo=UTC),
        )
    )
    session.commit()
    http = FakeHttp(error=True)

    resultado = FrankfurterFxClient(cfg, session, http=http).get_rate(date(2026, 6, 10))

    assert resultado["rate"] == Decimal("1.1539")
    assert resultado["source"] == "manual" and resultado["cached"] is True
    assert http.calls == 0


def test_comision_global_25_por_ciento_y_sustitucion_individual(settings: Settings) -> None:
    assert settings.default_commission_pct == Decimal("0.025")
    fx = _FxFijo(Decimal("1.1000"))
    default = quote_change(Decimal("1000.00"), "EUR", "USD", settings=settings, fx=fx)
    assert default["commission_eur"] == Decimal("25.000000")
    assert default["net_asset"] == Decimal("1072.500000")
    assert default["commission_pct"] == Decimal("0.025")

    individual = quote_change(
        Decimal("1000.00"), "EUR", "USD", Decimal("0.010000"), settings=settings, fx=fx
    )
    assert individual["commission_eur"] == Decimal("10.000000")
    assert individual["net_asset"] == Decimal("1089.000000")

    zero = quote_change(Decimal("1000.00"), "EUR", "USD", Decimal("0"), settings=settings, fx=fx)
    assert zero["commission_eur"] == Decimal("0.000000")


def test_operacion_guarda_comision_individual_y_rechaza_rango(
    services: SimpleNamespace, session: Session
) -> None:
    data = OperationCreate(
        operation_type="buy_crypto_eur",
        occurred_at="2026-06-10T10:00:00Z",
        eur_amount=Decimal("1000.00"),
        exchange_rate=Decimal("1.1539"),
        commission_pct=Decimal("0.015000"),
    )
    op = services.operations.create_operation(data)
    session.expire_all()
    assert session.get(Operation, op.id).commission_pct == Decimal("0.015000")
    with pytest.raises(ValidationError):
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at="2026-06-10T10:00:00Z",
            commission_pct=Decimal("1.5"),
        )


@pytest.mark.parametrize(
    "tipo, esperado", [(1.08559, Decimal("1.0856")), (1.08555, Decimal("1.0856"))]
)
def test_tipo_de_la_fuente_se_redondea_a_cuatro_decimales_antes_de_guardar(
    settings: Settings, session: Session, tipo: float, esperado: Decimal
) -> None:
    """RF-26: el tipo se redondea con ROUND_HALF_UP y se guarda y devuelve con cuatro decimales."""
    http = FakeHttp({"date": "2026-06-10", "rate": tipo})

    resultado = FrankfurterFxClient(settings, session, http=http).get_rate(date(2026, 6, 10))

    assert resultado["rate"] == esperado
    assert session.scalars(select(ExchangeRate)).one().rate == esperado


def test_fila_cacheada_con_diez_decimales_se_devuelve_con_cuatro(
    settings: Settings, session: Session
) -> None:
    """RF-26: una fila guardada antes del cambio sale con cuatro decimales al leerla."""
    cfg = settings.model_copy(update={"fx_rate_source": "manual"})
    session.add(
        ExchangeRate(
            rate_date=date(2026, 6, 10),
            base_currency="EUR",
            quote_currency="USD",
            rate=Decimal("1.0855912345"),
            source="manual",
            provider="manual",
            fetched_at=datetime(2026, 6, 10, tzinfo=UTC),
        )
    )
    session.commit()
    http = FakeHttp(error=True)

    resultado = FrankfurterFxClient(cfg, session, http=http).get_rate(date(2026, 6, 10))

    assert resultado["rate"] == Decimal("1.0856")
    assert http.calls == 0


def test_tipo_de_la_fuente_que_redondea_a_cero_se_rechaza_sin_guardar(
    settings: Settings, session: Session
) -> None:
    """RF-26: un tipo que da cero tras redondear se rechaza y no se guarda ningún valor cero."""
    http = FakeHttp({"date": "2026-06-10", "rate": 0.00004})

    with pytest.raises(ExternalError):
        FrankfurterFxClient(settings, session, http=http).get_rate(date(2026, 6, 10))

    assert session.scalars(select(ExchangeRate)).all() == []
