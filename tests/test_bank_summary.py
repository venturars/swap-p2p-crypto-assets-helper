"""Resumen agregado de movimientos bancarios: totales, filtros, decimales y signo."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import count
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, BankAccount, BankTransaction
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import BankSyncService
from crypto_manager.ui import bank_explorer

_SEQUENCE = count(1)


def _account(session: Session) -> BankAccount:
    """Cuenta EUR de prueba, creada una sola vez por sesión."""
    account = session.scalars(select(BankAccount).where(BankAccount.provider == "revolut")).first()
    if account is None:
        account = BankAccount(
            provider="revolut",
            external_account_id="revolut-current-eur",
            name="Revolut Current (EUR)",
            currency="EUR",
        )
        session.add(account)
        session.flush()
    return account


def _movimiento(
    session: Session,
    *,
    booking: date,
    amount: str,
    counterparty: str | None,
    status: str = "completed",
) -> None:
    """Inserta un movimiento EUR; el sentido sale del signo del importe, como en el extracto."""
    value = Decimal(amount)
    session.add(
        BankTransaction(
            account_id=_account(session).id,
            provider="revolut",
            booking_date=booking,
            description=counterparty,
            counterparty_name=counterparty,
            amount_eur=abs(value),
            currency="EUR",
            status=status,
            direction="outgoing" if value < 0 else "incoming",
            fingerprint=f"test-resumen-{next(_SEQUENCE)}",
        )
    )
    session.flush()


def _movimiento_guardado(
    session: Session,
    *,
    booking: date,
    amount_eur: str,
    direction: str,
    counterparty: str,
) -> None:
    """Inserta una fila con el signo tal cual está guardado, sin normalizarlo."""
    session.add(
        BankTransaction(
            account_id=_account(session).id,
            provider="revolut",
            booking_date=booking,
            description=counterparty,
            counterparty_name=counterparty,
            amount_eur=Decimal(amount_eur),
            currency="EUR",
            status="completed",
            direction=direction,
            fingerprint=f"test-signo-{next(_SEQUENCE)}",
        )
    )
    session.flush()


def _movimientos_mixtos(session: Session) -> None:
    """Dos contrapartes en dos meses: entradas 110.10, salidas 110.25."""
    _movimiento(session, booking=date(2026, 1, 10), amount="100.10", counterparty="Alpha")
    _movimiento(session, booking=date(2026, 2, 5), amount="-30.00", counterparty="Alpha")
    _movimiento(session, booking=date(2026, 1, 20), amount="-80.25", counterparty="Beta")
    _movimiento(session, booking=date(2026, 2, 15), amount="10.00", counterparty="Beta")


def _html(root: widgets.Widget) -> str:
    def walk(widget: widgets.Widget):
        yield widget
        for child in getattr(widget, "children", ()) or ():
            yield from walk(child)

    return "".join(w.value for w in walk(root) if isinstance(w, widgets.HTML))


def test_resumen_suma_entradas_salidas_y_netos_en_decimal(
    settings: Settings, session: Session
) -> None:
    _movimientos_mixtos(session)
    resumen = BankSyncService(session, settings).summary()

    assert resumen["incoming"] == Decimal("110.10")
    assert resumen["outgoing"] == Decimal("110.25")
    assert resumen["net"] == Decimal("-0.15")
    assert resumen["count"] == 4
    assert all(isinstance(resumen[k], Decimal) for k in ("incoming", "outgoing", "net")), (
        "los totales deben ser Decimal"
    )
    assert set(resumen) == {"incoming", "outgoing", "net", "count"}


def test_resumen_respeta_los_filtros_de_la_lista(settings: Settings, session: Session) -> None:
    _movimientos_mixtos(session)
    service = BankSyncService(session, settings)

    solo_salidas = BankTransactionFilter(direction="outgoing")
    resumen = service.summary(solo_salidas)
    assert resumen["count"] == len(service.list_transactions(solo_salidas)) == 2
    assert resumen["incoming"] == Decimal("0.00")
    assert resumen["outgoing"] == Decimal("110.25")

    solo_febrero = BankTransactionFilter(date_from=date(2026, 2, 1), date_to=date(2026, 2, 28))
    resumen = service.summary(solo_febrero)
    assert resumen["count"] == len(service.list_transactions(solo_febrero)) == 2
    assert resumen["incoming"] == Decimal("10.00")
    assert resumen["outgoing"] == Decimal("30.00")


def test_resumen_vacio_devuelve_ceros_y_listas_vacias(settings: Settings, session: Session) -> None:
    resumen = BankSyncService(session, settings).summary()
    assert resumen == {
        "incoming": Decimal("0.00"),
        "outgoing": Decimal("0.00"),
        "net": Decimal("0.00"),
        "count": 0,
    }


def test_resumen_conserva_dos_decimales(settings: Settings, session: Session) -> None:
    _movimiento(session, booking=date(2026, 4, 1), amount="0.10", counterparty="Delta")
    _movimiento(session, booking=date(2026, 4, 2), amount="0.20", counterparty="Delta")
    _movimiento(session, booking=date(2026, 4, 3), amount="-0.05", counterparty="Delta")

    resumen = BankSyncService(session, settings).summary()
    assert str(resumen["incoming"]) == "0.30"
    assert str(resumen["outgoing"]) == "0.05"
    assert str(resumen["net"]) == "0.25"


def test_resumen_neto_negativo_sin_recorte(settings: Settings, session: Session) -> None:
    _movimiento(session, booking=date(2026, 5, 1), amount="5.00", counterparty="Epsilon")
    _movimiento(session, booking=date(2026, 5, 2), amount="-12.50", counterparty="Epsilon")

    resumen = BankSyncService(session, settings).summary()
    assert resumen["net"] == Decimal("-7.50")
    assert str(resumen["net"]) == "-7.50"


def test_resumen_con_rango_invertido_no_muestra_cifras_parciales(
    settings: Settings, session: Session
) -> None:
    _movimientos_mixtos(session)
    session.commit()  # el explorador abre sesión propia y solo ve filas confirmadas

    invertido = BankTransactionFilter(date_from=date(2026, 2, 1), date_to=date(2026, 1, 1))
    with pytest.raises(DomainError) as error:
        BankSyncService(session, settings).summary(invertido)
    assert error.value.code == "FILTRO_NO_VALIDO"

    viewer = bank_explorer.build_bank_explorer(settings)
    assert "<h4>Resumen</h4>" in _html(viewer)

    def boton(label: str) -> widgets.Button:
        for widget in _walk(viewer):
            if isinstance(widget, widgets.Button) and widget.description == label:
                return widget
        raise AssertionError(label)

    def campo(description: str) -> widgets.Text:
        for widget in _walk(viewer):
            if isinstance(widget, widgets.Text) and widget.description == description:
                return widget
        raise AssertionError(description)

    campo("Desde").value = "2026-02-01"
    campo("Hasta").value = "2026-01-01"
    boton("Aplicar filtros").click()
    texto = _html(viewer)
    assert "<h4>Resumen</h4>" not in texto
    assert "invertido" in texto


def _walk(widget: widgets.Widget):
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def test_resumen_no_registra_datos_personales(settings: Settings, session: Session) -> None:
    _movimientos_mixtos(session)
    session.commit()
    service = BankSyncService(session, settings)
    auditorias_antes = session.scalar(select(func.count()).select_from(AuditLog))

    resumen: dict[str, Any] = service.summary()

    # RNF-03: no escribe ni registra auditoría.
    assert not session.new and not session.dirty and not session.deleted
    assert session.scalar(select(func.count()).select_from(AuditLog)) == auditorias_antes

    # RGPD-01: solo totales; nada nuevo en el diccionario.
    assert set(resumen) == {"incoming", "outgoing", "net", "count"}

    # RGPD-03: el error de filtro no lleva nombres de contraparte ni importes.
    with pytest.raises(DomainError) as error:
        service.summary(BankTransactionFilter(date_from=date(2026, 2, 1), date_to=date(2026, 1, 1)))
    assert "Alpha" not in error.value.message and "Beta" not in error.value.message
    assert "110" not in error.value.message


def test_resumen_inmune_al_signo_guardado(settings: Settings, session: Session) -> None:
    # Escenario 2 y CB-06: la fila AIS con +3,76 y la histórica del CSV con -3,76 suman igual.
    _movimiento_guardado(
        session,
        booking=date(2026, 6, 1),
        amount_eur="3.76",
        direction="outgoing",
        counterparty="Ejemplo",
    )
    resumen = BankSyncService(session, settings).summary()
    assert resumen["outgoing"] == Decimal("3.76")
    assert resumen["incoming"] == Decimal("0.00")
    assert resumen["net"] == Decimal("-3.76")

    _movimiento_guardado(
        session,
        booking=date(2026, 6, 2),
        amount_eur="-3.76",
        direction="outgoing",
        counterparty="Ejemplo",
    )
    resumen = BankSyncService(session, settings).summary()
    assert resumen["outgoing"] == Decimal("7.52")
    assert resumen["net"] == Decimal("-7.52")


def test_resumen_con_salida_guardada_en_positivo_y_entrada(
    settings: Settings, session: Session
) -> None:
    _movimiento_guardado(
        session,
        booking=date(2026, 6, 3),
        amount_eur="10.01",
        direction="incoming",
        counterparty="Ana",
    )
    _movimiento_guardado(
        session,
        booking=date(2026, 6, 4),
        amount_eur="3.76",
        direction="outgoing",
        counterparty="Ana",
    )
    resumen = BankSyncService(session, settings).summary()
    assert resumen["incoming"] == Decimal("10.01")
    assert resumen["outgoing"] == Decimal("3.76")
    assert resumen["net"] == Decimal("6.25")
    assert all(isinstance(resumen[k], Decimal) for k in ("incoming", "outgoing", "net"))


def test_resumen_solo_totales_sin_desgloses(settings: Settings, session: Session) -> None:
    # Escenario 5, RF-07 y RF-08: el diccionario y la tabla solo muestran totales.
    _movimientos_mixtos(session)
    session.commit()

    resumen = BankSyncService(session, settings).summary()
    assert set(resumen) == {"incoming", "outgoing", "net", "count"}

    texto = bank_explorer.render_bank_summary(resumen)
    assert "<h4>Resumen</h4>" in texto
    assert "Entradas EUR" in texto and "Salidas EUR" in texto and "Neto EUR" in texto
    assert "Por contraparte" not in texto
    assert "Por mes" not in texto
    assert "Alpha" not in texto and "Beta" not in texto

    from crypto_manager.operations import service as servicio_modulo

    for retirado in ("_group_rows", "_counterparty_key", "_month_key", "SIN_CONTRAPARTE"):
        assert not hasattr(servicio_modulo, retirado), retirado


def test_filtro_provider_sigue_en_el_servicio(settings: Settings, session: Session) -> None:
    # CB-02 y RF-10: el filtro por proveedor sigue en el servicio aunque la UI ya no lo envíe.
    _movimiento(session, booking=date(2026, 7, 1), amount="10.00", counterparty="Revolut")
    session.add(
        BankTransaction(
            account_id=_account(session).id,
            provider="otro-banco",
            booking_date=date(2026, 7, 2),
            description="Otro",
            counterparty_name="Otro",
            amount_eur=Decimal("20.00"),
            currency="EUR",
            status="completed",
            direction="incoming",
            fingerprint=f"test-provider-{next(_SEQUENCE)}",
        )
    )
    session.commit()
    service = BankSyncService(session, settings)

    solo_revolut = BankTransactionFilter(provider="revolut")
    filas = service.list_transactions(solo_revolut)
    assert [f["counterparty_name"] for f in filas] == ["Revolut"]
    resumen = service.summary(solo_revolut)
    assert resumen["count"] == 1
    assert resumen["incoming"] == Decimal("10.00")
