"""Pantalla ``hot_swap`` (UI): escenarios 3, 6 a 10 con ipywidgets y base SQLite temporal.

Sigue el estilo de ``tests/test_accounts_hub_ui.py``: sin navegador, servicios dobles o parcheados
en la clase, y ninguna prueba sale a la red. Los refrescos se comprueban con dobles que registran
llamadas; el alta de efectivo y el enlace usan la base temporal real; el cálculo no persiste nada.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from cuaderno_helpers import celdas_de_codigo
from link_helpers import (  # noqa: F401 - fixtures autouse y constructores de datos
    banco,
    bloquear_red,
    cadena,
    cartera,
    efectivo,
    fijar_tipos,
)
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import CashMovement, ExchangeRate, TransferLink, TransferLinkLeg
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.service import BankSyncService, WalletService
from crypto_manager.ui import hot_swap, show_hot_swap
from crypto_manager.ui.hot_swap import build_hot_swap

pytestmark = [pytest.mark.ui, pytest.mark.cuadernos]

CHAIN = 8453
DIA = date(2026, 5, 10)


@pytest.fixture(autouse=True)
def _fuente_sin_tipo(instalar_tipos: Any) -> None:
    """La fuente de tipos no responde: ninguna prueba de esta pantalla sale a la red."""
    instalar_tipos({})


def _recorrer(raiz: widgets.Widget):
    yield raiz
    for hijo in getattr(raiz, "children", ()) or ():
        yield from _recorrer(hijo)


def _html(raiz: widgets.Widget) -> str:
    return "".join(
        w.value for w in _recorrer(raiz) if isinstance(w, widgets.HTML) and isinstance(w.value, str)
    )


def _boton(raiz: widgets.Widget, descripcion: str) -> widgets.Button:
    for widget in _recorrer(raiz):
        if isinstance(widget, widgets.Button) and widget.description == descripcion:
            return widget
    raise AssertionError(f"No se encontró botón {descripcion!r}")


def _campo(raiz: widgets.Widget, descripcion: str) -> widgets.Text:
    return next(
        w for w in _recorrer(raiz) if isinstance(w, widgets.Text) and w.description == descripcion
    )


def _desplegable(raiz: widgets.Widget, descripcion: str) -> widgets.Dropdown:
    return next(
        w
        for w in _recorrer(raiz)
        if isinstance(w, widgets.Dropdown) and w.description == descripcion
    )


def _opciones_wallet(raiz: widgets.Widget) -> list[str]:
    return [o for o in _desplegable(raiz, "Ingreso").options if o.startswith("Wallet")]


def _pata_wallet(opciones: list[str], wallet_alias: str) -> str:
    return next(o for o in opciones if wallet_alias in o)


def _recuento_tablas(session: Session) -> dict[str, int]:
    """Filas por tabla: cualquier escritura en la base durante el cálculo cambia el recuento."""
    tablas = inspect(session.get_bind()).get_table_names()
    session.expire_all()
    return {
        tabla: int(session.execute(text(f'SELECT COUNT(*) FROM "{tabla}"')).scalar_one())
        for tabla in sorted(tablas)
    }


def _registrar_servicios(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Sustituye los servicios de sincronización por dobles que registran cada llamada."""
    llamadas: list[tuple[Any, ...]] = []

    def sync_now(self: BankSyncService) -> None:
        llamadas.append(("banco",))

    def sync_wallet(self: WalletService, wallet_id: int, chain_id: int) -> None:
        llamadas.append(("wallet", wallet_id, chain_id))

    monkeypatch.setattr(BankSyncService, "sync_now", sync_now)
    monkeypatch.setattr(WalletService, "sync_wallet", sync_wallet)
    return llamadas


def test_show_hot_swap_exportado_y_cuaderno_lo_llama() -> None:
    """RF-01: `crypto_manager.ui` exporta `show_hot_swap` y la celda del cuaderno la llama."""
    from crypto_manager import ui

    assert "show_hot_swap" in ui.__all__
    assert ui.show_hot_swap is show_hot_swap

    fuentes = [fuente for fuente in celdas_de_codigo("hot_swap") if fuente.strip()]
    assert len(fuentes) == 1
    assert fuentes[0] == "from crypto_manager.ui import show_hot_swap\n\nshow_hot_swap()"


def test_aviso_orientativo_visible(settings: Settings) -> None:
    """Escenario 10, RF-05 y RF-07: aviso visible, comisión por defecto, patas base y candidatos."""
    viewer = build_hot_swap(settings)

    avisos = [w.value for w in _recorrer(viewer) if isinstance(w, widgets.HTML)]
    assert any("orientativo" in valor.lower() for valor in avisos), "el aviso cuelga de la pantalla"
    assert _campo(viewer, "Comisión %").value == "2.5"
    ingreso = _desplegable(viewer, "Ingreso")
    assert "Banco EUR" in ingreso.options and "Efectivo EUR" in ingreso.options
    assert list(_desplegable(viewer, "Entrada").options) == ["sin candidatos"]


def test_calculo_no_persiste_nada(settings: Settings, session: Session) -> None:
    """Escenario 3: cambiar la comisión recalcula el envío y nada de la calculadora se escribe."""
    viewer = build_hot_swap(settings)
    _campo(viewer, "Importe").value = "100"
    antes = _recuento_tablas(session)

    _boton(viewer, "Calcular").click()
    con_defecto = _html(viewer)
    assert "97.500000" in con_defecto
    assert "2.500000" in con_defecto

    _campo(viewer, "Comisión %").value = "10"
    _boton(viewer, "Calcular").click()
    recalculado = _html(viewer)
    assert "90.000000" in recalculado
    assert "97.500000" not in recalculado

    assert _recuento_tablas(session) == antes
    assert session.scalar(select(func.count(ExchangeRate.id))) == 0
    assert session.scalar(select(func.count(TransferLink.id))) == 0


def test_fallo_de_api_muestra_error_sin_importes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 6: `ExternalError` del servicio → error legible en pantalla, sin ningún importe."""

    def falla(*_args: object, **_kwargs: object) -> None:
        raise ExternalError("La API de precios no devolvió una cotización usable")

    monkeypatch.setattr(hot_swap, "quote_change", falla)
    viewer = build_hot_swap(settings)
    _campo(viewer, "Importe").value = "100"

    _boton(viewer, "Calcular").click()

    vista = _html(viewer)
    assert "Error al calcular el cambio" in vista
    assert "La API de precios no devolvió una cotización usable" in vista
    assert "Bruto" not in vista
    assert "Envío neto" not in vista
    assert "100.000000" not in vista


def test_refrescos_llaman_a_los_servicios(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7: banco → `sync_now`; wallet seleccionada → `sync_wallet` con su cartera y red."""
    primera = cartera(session)
    cadena(
        session, primera, code="ETH_TEST", dia=DIA, importe="1", direccion="incoming", simbolo="ETH"
    )
    session.commit()
    llamadas = _registrar_servicios(monkeypatch)

    viewer = build_hot_swap(settings)
    opciones = _opciones_wallet(viewer)
    assert opciones, "la cartera con token mapeado aparece como pata"
    _desplegable(viewer, "Ingreso").value = opciones[0]
    _desplegable(viewer, "Envío").value = "Efectivo EUR"

    _boton(viewer, "Refrescar banco").click()
    assert llamadas == [("banco",)]

    llamadas.clear()
    _boton(viewer, "Refrescar wallet").click()
    assert llamadas == [("wallet", primera.id, CHAIN)]


def test_refrescar_todo_solo_banco_y_wallets_de_las_patas(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7 y RF-08: «Refrescar todo» invoca exactamente el banco y las dos patas."""
    wallets = [cartera(session) for _ in range(3)]
    for wallet in wallets:
        cadena(
            session,
            wallet,
            code="ETH_TEST",
            dia=DIA,
            importe="1",
            direccion="incoming",
            simbolo="ETH",
        )
    session.commit()
    llamadas = _registrar_servicios(monkeypatch)

    viewer = build_hot_swap(settings)
    opciones = _opciones_wallet(viewer)
    assert len(opciones) == 3
    _desplegable(viewer, "Ingreso").value = _pata_wallet(opciones, wallets[0].alias)
    _desplegable(viewer, "Envío").value = _pata_wallet(opciones, wallets[1].alias)

    _boton(viewer, "Refrescar todo").click()
    assert llamadas == [
        ("banco",),
        ("wallet", wallets[0].id, CHAIN),
        ("wallet", wallets[1].id, CHAIN),
    ]

    # Con patas de banco y efectivo no hay ninguna wallet que sincronizar: solo el banco.
    llamadas.clear()
    _desplegable(viewer, "Ingreso").value = "Banco EUR"
    _desplegable(viewer, "Envío").value = "Efectivo EUR"
    _boton(viewer, "Refrescar todo").click()
    assert llamadas == [("banco",)]


def test_alta_manual_efectivo_aparece_en_candidatos(settings: Settings, session: Session) -> None:
    """Escenario 8 y RF-08: el alta manual queda persistida y seleccionable en su lado."""
    viewer = build_hot_swap(settings)
    _campo(viewer, "Fecha").value = DIA.isoformat()
    _desplegable(viewer, "Sentido").value = "incoming"
    _campo(viewer, "Importe EUR").value = "50,50"
    _campo(viewer, "Descripción").value = "Cambio en caliente"

    _boton(viewer, "Dar de alta").click()

    session.expire_all()
    movimiento = session.scalars(select(CashMovement)).one()
    assert movimiento.amount_eur == Decimal("50.50")
    assert movimiento.direction == "incoming"
    assert "registrado como entrada" in _html(viewer)
    entrada = list(_desplegable(viewer, "Entrada").options)
    salida = list(_desplegable(viewer, "Salida").options)
    assert any(o.startswith(f"efectivo:{movimiento.id}") for o in entrada)
    assert not any(o.startswith(f"efectivo:{movimiento.id}") for o in salida)


def test_crear_enlace_guarda_valoracion_no_cifras_orientativas(
    settings: Settings, session: Session
) -> None:
    """Escenario 9 y RF-09: el enlace guarda los movimientos y su valoración; no la calculadora."""
    mov_banco = banco(session, dia=DIA, importe="120.00", direccion="incoming")
    mov_efectivo = efectivo(session, dia=DIA, importe="90.00", direccion="outgoing")
    session.commit()

    viewer = build_hot_swap(settings)
    # Primero se usa la calculadora: sus cifras (1000 y 975) no deben llegar al enlace.
    _campo(viewer, "Importe").value = "1000"
    _desplegable(viewer, "Ingreso").value = "Banco EUR"
    _desplegable(viewer, "Envío").value = "Efectivo EUR"
    _boton(viewer, "Calcular").click()
    assert "975.000000" in _html(viewer)

    _desplegable(viewer, "Entrada").value = next(
        o for o in _desplegable(viewer, "Entrada").options if o.startswith(f"banco:{mov_banco.id}")
    )
    _desplegable(viewer, "Salida").value = next(
        o
        for o in _desplegable(viewer, "Salida").options
        if o.startswith(f"efectivo:{mov_efectivo.id}")
    )
    _boton(viewer, "Crear enlace").click()

    session.expire_all()
    enlace = session.scalars(select(TransferLink)).one()
    piernas = session.scalars(
        select(TransferLinkLeg).where(TransferLinkLeg.link_id == enlace.id)
    ).all()
    assert len(piernas) == 2
    by_side = {pierna.side: pierna for pierna in piernas}
    assert by_side["incoming"].bank_transaction_id == mov_banco.id
    assert by_side["incoming"].eur_value == Decimal("120.00")
    assert by_side["outgoing"].cash_movement_id == mov_efectivo.id
    assert by_side["outgoing"].eur_value == Decimal("90.00")
    assert session.scalar(select(func.count(ExchangeRate.id))) == 0

    vista_enlace = next(
        w.value for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Enlace" in w.value
    )
    assert "120.00" in vista_enlace and "90.00" in vista_enlace
    assert "975" not in vista_enlace
    assert "1000" not in vista_enlace
