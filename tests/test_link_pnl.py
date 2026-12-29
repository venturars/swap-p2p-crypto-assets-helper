"""Resultado operativo por periodo: día, semana ISO, mes y año (RF-48).

Cubre los escenarios 7 y 8 de la spec y RF-36: el beneficio de un enlace es entrada EUR menos
salida EUR, sin comisión. Los enlaces se guardan directamente en la base de prueba para aislar la
agregación; el alta real con valoración se prueba en ``test_transfer_links.py``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from link_helpers import banco, bloquear_red, efectivo  # noqa: F401 - fixture autouse
from sqlalchemy.orm import Session

from crypto_manager.accounting.link_pnl import aggregate_profit, period_key
from crypto_manager.models import TransferLink, TransferLinkLeg
from crypto_manager.operations.errors import DomainError


def _enlace_guardado(
    session: Session,
    *,
    dia: date,
    eur_in: str,
    eur_out: str,
    activo: bool = True,
) -> TransferLink:
    """Enlace propio con sus dos movimientos en EUR ya valorados (RF-45: siempre valorado)."""
    entrada = banco(session, dia=dia, importe=eur_in, direccion="incoming")
    salida = efectivo(session, dia=dia, importe=eur_out, direccion="outgoing")
    ahora = datetime(2026, 6, 10, tzinfo=UTC)
    link = TransferLink(
        link_date=dia,
        notes="",
        is_active=activo,
        updated_at=ahora,
    )
    session.add(link)
    session.flush()
    for side, origen in (
        ("incoming", {"bank_transaction_id": entrada.id}),
        ("outgoing", {"cash_movement_id": salida.id}),
    ):
        session.add(
            TransferLinkLeg(
                link_id=link.id,
                side=side,
                asset_code="EUR",
                eur_value=Decimal(eur_in if side == "incoming" else eur_out),
                fx_rate_eur_usd=Decimal("1"),
                fx_rate_date=dia,
                fx_source="eur",
                **origen,
            )
        )
    session.flush()
    return link


def test_semana_iso_usa_anio_iso(session: Session) -> None:
    """Escenario 7: 28 de diciembre de 2026 y 1 de enero de 2027 caen en 2026-W53."""
    assert period_key(date(2026, 12, 28), "week") == "2026-W53"
    assert period_key(date(2027, 1, 1), "week") == "2026-W53"

    _enlace_guardado(session, dia=date(2026, 12, 28), eur_in="10.00", eur_out="10.00")
    _enlace_guardado(session, dia=date(2027, 1, 1), eur_in="20.00", eur_out="15.00")
    session.commit()

    resultado = aggregate_profit(session, "week")

    assert [b["key"] for b in resultado["buckets"]] == ["2026-W53"]
    bucket = resultado["buckets"][0]
    assert bucket["links"] == 2
    assert bucket["profit_eur"] == Decimal("5.00")


def test_claves_de_periodo_con_formato_fijado() -> None:
    dia = date(2026, 6, 10)
    assert period_key(dia, "day") == "2026-06-10"
    assert period_key(dia, "month") == "2026-06"
    assert period_key(dia, "year") == "2026"
    assert period_key(date(2026, 1, 3), "week") == "2026-W01"


def test_periodos_suman_solo_enlaces_activos_valorados(session: Session) -> None:
    """Escenario 8 (RF-48): dos enlaces de junio de 2026 se suman; no hay estado pendiente."""
    _enlace_guardado(session, dia=date(2026, 6, 10), eur_in="100.00", eur_out="92.59")
    _enlace_guardado(session, dia=date(2026, 6, 10), eur_in="50.00", eur_out="40.00")
    session.commit()

    por_dia = aggregate_profit(session, "day")
    por_mes = aggregate_profit(session, "month")
    por_anio = aggregate_profit(session, "year")

    for resultado in (por_dia, por_mes, por_anio):
        assert resultado["totals"]["links"] == 2
        assert "pending" not in resultado["totals"]
        assert resultado["totals"]["profit_eur"] == Decimal("17.41")
        assert resultado["totals"]["eur_in"] == Decimal("150.00")
        assert resultado["totals"]["eur_out"] == Decimal("132.59")

    dia_valorado = por_dia["buckets"][0]
    assert dia_valorado["key"] == "2026-06-10"
    assert dia_valorado["links"] == 2
    assert "pending" not in dia_valorado
    assert por_mes["buckets"][0]["key"] == "2026-06"
    assert por_anio["buckets"][0]["key"] == "2026"


def test_enlace_sin_dos_movimientos_se_rechaza_al_agregar(session: Session) -> None:
    """Un enlace guardado sin uno de sus lados no tiene beneficio: el resultado se detiene."""
    link = _enlace_guardado(session, dia=date(2026, 6, 11), eur_in="30.00", eur_out="30.00")
    session.execute(
        TransferLinkLeg.__table__.delete().where(
            TransferLinkLeg.link_id == link.id, TransferLinkLeg.side == "outgoing"
        )
    )
    session.commit()

    with pytest.raises(DomainError) as exc:
        aggregate_profit(session, "month")
    assert exc.value.code == "ENLACE_INCOMPLETO"


def test_sin_enlaces_el_total_es_cero(session: Session) -> None:
    resultado = aggregate_profit(session, "month")

    assert resultado["totals"]["links"] == 0
    assert resultado["totals"]["eur_in"] == Decimal("0.00")
    assert resultado["totals"]["profit_eur"] == Decimal("0.00")


def test_enlaces_inactivos_no_cuentan(session: Session) -> None:
    _enlace_guardado(session, dia=date(2026, 6, 10), eur_in="10.00", eur_out="10.00", activo=False)
    session.commit()

    resultado = aggregate_profit(session, "day")

    assert resultado["buckets"] == []
    assert resultado["totals"]["links"] == 0


def test_rango_de_fechas_y_buckets_ordenados(session: Session) -> None:
    _enlace_guardado(session, dia=date(2026, 3, 1), eur_in="1.00", eur_out="1.00")
    _enlace_guardado(session, dia=date(2026, 1, 15), eur_in="2.00", eur_out="1.00")
    _enlace_guardado(session, dia=date(2026, 2, 2), eur_in="3.00", eur_out="1.00")
    session.commit()

    todo = aggregate_profit(session, "month")
    acotado = aggregate_profit(
        session, "month", date_from=date(2026, 2, 1), date_to=date(2026, 2, 28)
    )

    assert [b["key"] for b in todo["buckets"]] == ["2026-01", "2026-02", "2026-03"]
    assert [b["key"] for b in acotado["buckets"]] == ["2026-02"]
    assert acotado["totals"]["profit_eur"] == Decimal("2.00")


def test_periodo_y_rango_no_validos_se_rechazan(session: Session) -> None:
    with pytest.raises(DomainError) as periodo:
        aggregate_profit(session, "quarter")  # type: ignore[arg-type]
    assert periodo.value.code == "PERIODO_NO_VALIDO"

    with pytest.raises(DomainError) as rango:
        aggregate_profit(session, "day", date_from=date(2026, 2, 1), date_to=date(2026, 1, 1))
    assert rango.value.code == "RANGO_NO_VALIDO"
