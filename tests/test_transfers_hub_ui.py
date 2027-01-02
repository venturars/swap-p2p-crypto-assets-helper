"""Pantalla ``transfers_hub`` (UI): renombre, aviso único, limpieza, filas, fuentes, listados y
pie «Sincronizar listado» solo en las dos secciones de envío.

Sigue el estilo de ``tests/test_accounts_hub_ui.py``: sin navegador, servicios dobles o parcheados
en la clase, y ninguna prueba sale a la red. Los refrescos se comprueban con dobles que registran
llamadas; el alta de efectivo y el enlace usan la base temporal real; el cálculo no persiste nada.
Los listados de las secciones de envío se verifican con envoltorios que anotan el filtro recibido
y delegan en el servicio real sobre la base temporal.
"""

from __future__ import annotations

import html
import importlib
import re
import subprocess
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from cuaderno_helpers import (
    celdas_de_codigo,
    celdas_markdown,
    comprobar_arranque,
    orden_de_celdas,
)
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

from crypto_manager.accounting.prices import SOURCE_COINGECKO, SOURCE_FX
from crypto_manager.config.settings import Settings
from crypto_manager.models import CashMovement, ExchangeRate, TransferLink, TransferLinkLeg
from crypto_manager.operations.account_overview import AccountOverviewService
from crypto_manager.operations.errors import DomainError, ExternalError
from crypto_manager.operations.schemas import BankTransactionFilter, WalletTransactionFilter
from crypto_manager.operations.service import BankSyncService, WalletService
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.ui import show_transfers_hub, transfers_hub
from crypto_manager.ui.theme import (
    FILTER_FIELD_CLASS,
    FILTER_GROUP_CLASS,
    FILTER_ROW_CLASS,
    JOIN_CLASS,
    button_style,
    field_style,
)
from crypto_manager.ui.transfers_hub import build_transfers_hub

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
    """Sustituye los servicios de sincronización por dobles que registran cada llamada.

    Devuelven el contrato real: `sync_now` el diccionario con `sync` y `sync_wallet` la lista
    de resultados por red, todos `completed`, para que la pantalla siga su ruta de éxito.
    """
    llamadas: list[tuple[Any, ...]] = []

    def sync_now(self: BankSyncService) -> dict[str, Any]:
        llamadas.append(("banco",))
        return {"sync": {"inserted": 0, "duplicates": 0}}

    def sync_wallet(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        llamadas.append(("wallet", wallet_id, chain_id))
        return [_resultado_red(chain_id if chain_id is not None else CHAIN)]

    monkeypatch.setattr(BankSyncService, "sync_now", sync_now)
    monkeypatch.setattr(WalletService, "sync_wallet", sync_wallet)
    return llamadas


def _resultado_red(
    chain_id: int = CHAIN,
    status: str = "completed",
    error_summary: str | None = None,
    network: str = "Base",
) -> dict[str, Any]:
    """Entrada de la lista que devuelve `WalletService.sync_wallet` para una red."""
    return {
        "wallet_id": 1,
        "chain_id": chain_id,
        "network": network,
        "status": status,
        "start_block": None,
        "end_block": 100,
        "records_inserted": 0,
        "records_skipped": 0,
        "error_summary": error_summary,
    }


def test_export_y_cuaderno_usan_transfers_hub() -> None:
    """Escenario 1 y RF-01: export, cuaderno, tupla `CUADERNOS` y cero referencias versionadas."""
    from test_cuadernos_sin_cambio import CUADERNOS

    from crypto_manager import ui

    assert "show_transfers_hub" in ui.__all__
    assert ui.show_transfers_hub is show_transfers_hub
    assert hasattr(transfers_hub, "build_transfers_hub")
    assert not hasattr(transfers_hub, "show_hot_swap")
    with pytest.raises(ImportError):
        importlib.import_module("crypto_manager.ui.hot_swap")
    assert "transfers_hub" in CUADERNOS
    assert "hot_swap" not in CUADERNOS

    fuentes = [fuente for fuente in celdas_de_codigo("transfers_hub") if fuente.strip()]
    assert len(fuentes) == 1
    assert fuentes[0] == "from crypto_manager.ui import show_transfers_hub\n\nshow_transfers_hub()"

    raiz = Path(__file__).resolve().parents[1]
    versionado = subprocess.run(
        ["git", "grep", "-l", "hot_swap"],
        cwd=raiz,
        capture_output=True,
        text=True,
        check=False,
    )
    # Este fichero cita el nombre viejo precisamente para comprobar su ausencia: es el único.
    restantes = set(versionado.stdout.split()) - {"tests/test_transfers_hub_ui.py"}
    assert not restantes, f"quedan referencias versionadas a hot_swap: {sorted(restantes)}"


def _parchear_calculo(monkeypatch: pytest.MonkeyPatch, result: dict[str, Any]) -> None:
    """Doble de `quote_change` en el módulo de la pantalla: pinta el resultado controlado."""
    monkeypatch.setattr(transfers_hub, "quote_change", lambda *_a, **_k: dict(result))


def _resultado_calculadora(from_source: str | None, to_source: str | None) -> dict[str, Any]:
    """EUR→USDC controlado: importe introducido, comisión en EUR y fuentes del tipo por pata."""
    return {
        "amount": Decimal("100"),
        "from_symbol": "EUR",
        "to_symbol": "USDC",
        "commission_eur": Decimal("2.500000"),
        "net_asset": Decimal("121.875000"),
        "commission_pct": Decimal("0.025"),
        "rate": Decimal("1.250000"),
        "from_source": from_source,
        "to_source": to_source,
    }


def _seccion_box(viewer: widgets.Widget, titulo: str) -> widgets.Widget:
    """Contenedor de una sección: el widget raíz que sigue a su título."""
    children = list(viewer.children)
    for anterior, siguiente in zip(children, children[1:], strict=False):
        if isinstance(anterior, widgets.HTML) and titulo in (anterior.value or ""):
            return siguiente
    raise AssertionError(f"No se encontró la sección {titulo!r}")


def _pie_listado(box: widgets.Widget) -> tuple[widgets.Widget, ...]:
    """(aviso, paginación, página, listado) de una sección con el orden del explorador."""
    hijos = list(box.children)
    paginacion = next(
        w
        for w in hijos
        if isinstance(w, widgets.HBox) and JOIN_CLASS in getattr(w, "_dom_classes", ())
    )
    i = hijos.index(paginacion)
    return hijos[i - 2], paginacion, hijos[i + 1], hijos[i - 1]


def _boton_en(box: widgets.Widget, descripcion: str) -> widgets.Button:
    for widget in _recorrer(box):
        if isinstance(widget, widgets.Button) and widget.description == descripcion:
            return widget
    raise AssertionError(f"No se encontró botón {descripcion!r} en la sección")


# Descripción del botón de pie que cierra las dos secciones de envío con listado (RF-02).
_PIES_SECCION = {
    "Envío por transferencia bancaria": "Sincronizar listado",
    "Envío desde wallet": "Sincronizar listado",
}


def _pie_seccion(viewer: widgets.Widget, titulo: str) -> widgets.Button:
    """Último hijo de la caja de la sección: su botón «Sincronizar listado»."""
    box = _seccion_box(viewer, titulo)
    pie = box.children[-1]
    assert isinstance(pie, widgets.Button), f"el pie de {titulo!r} no es un botón"
    assert pie.description == _PIES_SECCION[titulo]
    return pie


def _aviso_de(box: widgets.Widget, texto: str) -> widgets.HTML:
    """Hijo directo de la caja que muestra el aviso pedido, si lo hay."""
    return next(w for w in box.children if isinstance(w, widgets.HTML) and texto in (w.value or ""))


def _campo_en(box: widgets.Widget, descripcion: str) -> widgets.Text:
    return next(
        w for w in _recorrer(box) if isinstance(w, widgets.Text) and w.description == descripcion
    )


def _filas_tabla(texto_html: str) -> list[list[str]]:
    """Celdas de cada fila del cuerpo de una tabla pintada por `table_html`."""
    cuerpo = texto_html.split("<tbody>", 1)[-1].split("</tbody>", 1)[0]
    filas = re.findall(r"<tr[^>]*>(.*?)</tr>", cuerpo)
    return [re.findall(r"<td>(.*?)</td>", fila) for fila in filas]


def _grabar_listados(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[Any, ...]]]:
    """Envoltorios que registran cada llamada de los listados y delegan en el servicio real."""
    grabadas: dict[str, list[tuple[Any, ...]]] = {"banco": [], "wallet": []}
    lista_banco = BankSyncService.list_transactions
    lista_wallet = WalletService.wallet_transactions

    def banco_llamadas(
        self: BankSyncService,
        filters: BankTransactionFilter | None = None,
        sort_by: str = "date",
        descending: bool = True,
    ) -> list[dict[str, Any]]:
        grabadas["banco"].append((filters, sort_by, descending))
        return lista_banco(self, filters, sort_by, descending)

    def wallet_llamadas(
        self: WalletService,
        wallet_id: int,
        filters: WalletTransactionFilter | None = None,
        sort_by: str = "time",
        descending: bool = True,
    ) -> list[dict[str, Any]]:
        grabadas["wallet"].append((wallet_id, filters, sort_by, descending))
        return lista_wallet(self, wallet_id, filters, sort_by, descending)

    monkeypatch.setattr(BankSyncService, "list_transactions", banco_llamadas)
    monkeypatch.setattr(WalletService, "wallet_transactions", wallet_llamadas)
    return grabadas


def test_aviso_orientativo_visible(settings: Settings) -> None:
    """Escenario 10, RF-05 y RF-07: aviso visible, comisión por defecto, patas base y candidatos."""
    viewer = build_transfers_hub(settings)

    avisos = [w.value for w in _recorrer(viewer) if isinstance(w, widgets.HTML)]
    assert any("orientativo" in valor.lower() for valor in avisos), "el aviso cuelga de la pantalla"
    assert _campo(viewer, "Comisión %").value == "2,5"
    ingreso = _desplegable(viewer, "Ingreso")
    assert "Banco EUR" in ingreso.options and "Efectivo EUR" in ingreso.options
    assert list(_desplegable(viewer, "Entrada").options) == ["sin candidatos"]


def test_calculo_no_persiste_nada(settings: Settings, session: Session) -> None:
    """Escenario 3: cambiar la comisión recalcula el envío y nada de la calculadora se escribe."""
    viewer = build_transfers_hub(settings)
    _campo(viewer, "Importe").value = "100"
    antes = _recuento_tablas(session)

    _boton(viewer, "Calcular").click()
    con_defecto = _html(viewer)
    assert "97,500000" in con_defecto
    assert "2,500000" in con_defecto

    _campo(viewer, "Comisión %").value = "10"
    _boton(viewer, "Calcular").click()
    recalculado = _html(viewer)
    assert "90,000000" in recalculado
    assert "97,500000" not in recalculado

    assert _recuento_tablas(session) == antes
    assert session.scalar(select(func.count(ExchangeRate.id))) == 0
    assert session.scalar(select(func.count(TransferLink.id))) == 0


def test_fallo_de_api_muestra_error_sin_importes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 6: `ExternalError` del servicio → error legible en pantalla, sin ningún importe."""

    def falla(*_args: object, **_kwargs: object) -> None:
        raise ExternalError("La API de precios no devolvió una cotización usable")

    monkeypatch.setattr(transfers_hub, "quote_change", falla)
    viewer = build_transfers_hub(settings)
    _campo(viewer, "Importe").value = "100"

    _boton(viewer, "Calcular").click()

    vista = _html(viewer)
    assert "Error al calcular el cambio" in vista
    assert "La API de precios no devolvió una cotización usable" in vista
    assert "Bruto" not in vista
    assert "Envío neto" not in vista
    assert "100,000000" not in vista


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

    viewer = build_transfers_hub(settings)
    opciones = _opciones_wallet(viewer)
    assert opciones, "la cartera con token mapeado aparece como pata"
    _desplegable(viewer, "Ingreso").value = opciones[0]
    _desplegable(viewer, "Envío").value = "Efectivo EUR"

    _boton(viewer, "Sincronizar banco").click()
    assert llamadas == [("banco",)]

    llamadas.clear()
    _boton(viewer, "Sincronizar wallet").click()
    assert llamadas == [("wallet", primera.id, CHAIN)]


def test_refrescar_todo_solo_banco_y_wallets_de_las_patas(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7 y RF-08: «Sincronizar todo» invoca exactamente el banco y las dos patas."""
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

    viewer = build_transfers_hub(settings)
    opciones = _opciones_wallet(viewer)
    assert len(opciones) == 3
    _desplegable(viewer, "Ingreso").value = _pata_wallet(opciones, wallets[0].alias)
    _desplegable(viewer, "Envío").value = _pata_wallet(opciones, wallets[1].alias)

    _boton(viewer, "Sincronizar todo").click()
    assert llamadas == [
        ("banco",),
        ("wallet", wallets[0].id, CHAIN),
        ("wallet", wallets[1].id, CHAIN),
    ]

    # Con patas de banco y efectivo no hay ninguna wallet que sincronizar: solo el banco.
    llamadas.clear()
    _desplegable(viewer, "Ingreso").value = "Banco EUR"
    _desplegable(viewer, "Envío").value = "Efectivo EUR"
    _boton(viewer, "Sincronizar todo").click()
    assert llamadas == [("banco",)]


def test_alta_manual_efectivo_aparece_en_candidatos(settings: Settings, session: Session) -> None:
    """Escenario 4 y RF-04: el alta manual queda persistida y seleccionable en su lado."""
    viewer = build_transfers_hub(settings)
    _campo(viewer, "Fecha").value = DIA.isoformat()
    _desplegable(viewer, "Sentido").value = "incoming"
    _campo(viewer, "Importe EUR").value = "50,50"
    _campo(viewer, "Descripción").value = "Alta manual de efectivo"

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

    viewer = build_transfers_hub(settings)
    # Primero se usa la calculadora: sus cifras (1000 y 975) no deben llegar al enlace.
    _campo(viewer, "Importe").value = "1000"
    _desplegable(viewer, "Ingreso").value = "Banco EUR"
    _desplegable(viewer, "Envío").value = "Efectivo EUR"
    _boton(viewer, "Calcular").click()
    assert "975,000000" in _html(viewer)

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
    assert "120,00" in vista_enlace and "90,00" in vista_enlace
    assert "975" not in vista_enlace
    assert "1000" not in vista_enlace


def test_aviso_orientativo_aparece_una_sola_vez(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El aviso fijado en la spec cuelga de un único elemento visible de la pantalla."""
    aviso = (
        "Cálculo orientativo: la cotización y las cifras de la calculadora no se guardan. "
        "El enlace registra la valoración real de cada movimiento."
    )
    _parchear_calculo(monkeypatch, _resultado_calculadora(None, SOURCE_FX))
    viewer = build_transfers_hub(settings)

    def _contar() -> list[widgets.HTML]:
        return [w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and aviso in w.value]

    assert len(_contar()) == 1, "la pantalla construida muestra el aviso una sola vez"
    _campo(viewer, "Importe").value = "100"
    _boton(viewer, "Calcular").click()
    assert len(_contar()) == 1, "con el cálculo resuelto el aviso sigue en un único elemento"

    resultado = next(
        w.value
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and "121,875000" in w.value
    )
    assert aviso not in resultado, "render_quote no repite el aviso como banner del resultado"
    assert "Intercambio en caliente" not in _html(viewer), "el título ya no titula el nombre viejo"


def test_cambio_de_selector_limpia_los_resultados(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 5 y RF-05: cambio manual de selector vacía lo cálido y no recarga nada."""
    _registrar_servicios(monkeypatch)
    grabadas = _grabar_listados(monkeypatch)
    mov_banco = banco(session, dia=DIA, importe="120.00", direccion="incoming")
    mov_efectivo = efectivo(session, dia=DIA, importe="90.00", direccion="outgoing")
    session.commit()

    viewer = build_transfers_hub(settings)
    from_dd = _desplegable(viewer, "Ingreso")
    to_dd = _desplegable(viewer, "Envío")
    in_dd = _desplegable(viewer, "Entrada")
    out_dd = _desplegable(viewer, "Salida")

    in_dd.value = next(o for o in in_dd.options if o.startswith(f"banco:{mov_banco.id}"))
    out_dd.value = next(o for o in out_dd.options if o.startswith(f"efectivo:{mov_efectivo.id}"))
    _boton(viewer, "Crear enlace").click()
    link_view = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Enlace" in w.value
    )

    _campo(viewer, "Importe").value = "100"
    _boton(viewer, "Calcular").click()  # EUR↔EUR: tipo 1, sin salir a la red
    calc_view = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "97,500000" in w.value
    )

    _boton(viewer, "Sincronizar banco").click()
    refresh_view = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and "Banco sincronizado" in w.value
    )

    # Avisos de carga cálidos: la siguiente recarga falla por los servicios dobles.
    def falla_pata(self: AccountOverviewService, *_a: object, **_k: object) -> None:
        raise DomainError("patas sin cargar", code="PRUEBA")

    def falla_candidato(self: TransferLinkService, *_a: object, **_k: object) -> None:
        raise DomainError("candidatos sin cargar", code="PRUEBA")

    monkeypatch.setattr(AccountOverviewService, "summary", falla_pata)
    monkeypatch.setattr(TransferLinkService, "list_candidate_details", falla_candidato)
    _boton(viewer, "Sincronizar banco").click()
    legs_error = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and "patas sin cargar" in w.value
    )
    candidates_error = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and "candidatos sin cargar" in w.value
    )

    opciones = {dd: list(dd.options) for dd in (from_dd, to_dd, in_dd, out_dd)}
    llamadas_banco = len(grabadas["banco"])

    from_dd.value = "Efectivo EUR"
    assert calc_view.value == "", "la salida de la calculadora queda vacía"
    assert refresh_view.value == "", "los mensajes de refresco quedan vacíos"
    assert link_view.value == "", "el resultado del emparejamiento queda vacío"
    assert legs_error.value == "" and candidates_error.value == "", (
        "los avisos de carga quedan vacíos"
    )
    aviso = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and "Cálculo orientativo" in w.value
    )
    assert "Cálculo orientativo" in aviso.value, "el aviso orientativo fijo se conserva"
    for dropdown in (from_dd, to_dd, in_dd, out_dd):
        assert list(dropdown.options) == opciones[dropdown], "CB-05: las opciones no cambian"
    assert len(grabadas["banco"]) == llamadas_banco, "CB-05: un cambio manual no recarga listados"


def test_recarga_propia_conserva_el_aviso_de_la_accion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 4: las recargas propias no borran el aviso de la acción que las disparó."""
    _registrar_servicios(monkeypatch)
    mov_banco = banco(session, dia=DIA, importe="120.00", direccion="incoming")
    mov_efectivo = efectivo(session, dia=DIA, importe="90.00", direccion="outgoing")
    session.commit()

    viewer = build_transfers_hub(settings)
    in_dd = _desplegable(viewer, "Entrada")
    out_dd = _desplegable(viewer, "Salida")
    in_dd.value = next(o for o in in_dd.options if o.startswith(f"banco:{mov_banco.id}"))
    out_dd.value = next(o for o in out_dd.options if o.startswith(f"efectivo:{mov_efectivo.id}"))
    _boton(viewer, "Crear enlace").click()

    # El enlace consumió los candidatos: la recarga cambia los selectores y, con la guarda
    # `bulk`, no borra el aviso recién creado.
    assert in_dd.value == "sin candidatos", "la recarga propia cambió el selector"
    link_view = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Enlace" in w.value
    )
    assert "registrado" in link_view.value, "el aviso de la acción sigue visible tras su recarga"

    _campo(viewer, "Fecha").value = DIA.isoformat()
    _desplegable(viewer, "Sentido").value = "incoming"
    _campo(viewer, "Importe EUR").value = "50,50"
    _boton(viewer, "Dar de alta").click()
    assert "registrado como entrada" in _html(viewer)
    assert "registrado" in link_view.value, "la recarga del alta no borra el enlace confirmado"

    _boton(viewer, "Sincronizar banco").click()
    assert "Banco sincronizado" in _html(viewer), "el refresco sobrevive a su propia recarga"


def test_filas_del_resultado_en_el_orden_pactado(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenarios 1, 2 y 5: filas, orden y etiquetas del resultado de la calculadora."""
    _parchear_calculo(monkeypatch, _resultado_calculadora(None, SOURCE_FX))
    viewer = build_transfers_hub(settings)
    from_dd = _desplegable(viewer, "Ingreso")
    to_dd = _desplegable(viewer, "Envío")
    _campo(viewer, "Importe").value = "100"
    _boton(viewer, "Calcular").click()

    calc = next(w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Fuente" in w.value)
    filas = _filas_tabla(calc.value)
    assert [fila[0] for fila in filas] == [
        "Ingreso",
        "Ingreso",
        "Envío",
        "Salida",
        "Comisión",
        "Tipo",
        "Fuente",
    ]
    assert filas[0][1] == from_dd.value, "primer Ingreso: cuenta o activo de origen"
    assert filas[1][1] == "100 EUR", "RF-01: segundo Ingreso: importe introducido con su activo"
    assert filas[2][1] == to_dd.value, "Envío: cuenta o activo de destino"
    assert filas[3][1] == "121,875000", "Salida: importe resultante en el activo de destino"
    assert filas[4][1] == "2,500000 EUR (2,5 %)", "RF-04: comisión en EUR con su porcentaje"
    assert filas[5][1] == "1,250000 EUR/USDC", "RF-05: tipo con el par de las dos patas"
    assert filas[6][1], "Fuente: de dónde sale la cotización"

    vista = _html(viewer)
    assert "125,000000" not in vista, "RF-01: ya no se pinta el bruto convertido a USDC"
    assert "3,125000" not in vista, "RF-02: la comisión en unidades de destino ya no se pinta"

    # CB-01: un importe con decimales se pinta exacto, con su activo.
    _parchear_calculo(
        monkeypatch,
        _resultado_calculadora(None, SOURCE_FX) | {"amount": Decimal("100.50")},
    )
    _campo(viewer, "Importe").value = "100.50"
    _boton(viewer, "Calcular").click()
    calc = next(w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Fuente" in w.value)
    filas = _filas_tabla(calc.value)
    assert filas[1][1] == "100,50 EUR", "CB-01: el importe con decimales se pinta sin redondear"


def test_fila_tipo_identifica_el_par_de_activos(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 5 y CB-02: «Tipo» lleva el par de las dos patas; con EUR/EUR el valor es 1."""
    viewer = build_transfers_hub(settings)

    _parchear_calculo(monkeypatch, _resultado_calculadora(None, SOURCE_FX))
    _campo(viewer, "Importe").value = "100"
    _boton(viewer, "Calcular").click()
    calc = next(w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Fuente" in w.value)
    filas = {f[0]: f[1] for f in _filas_tabla(calc.value)}
    assert filas["Tipo"] == "1,250000 EUR/USDC", "RF-05: tipo con el par fijado en el plan"

    _parchear_calculo(
        monkeypatch,
        _resultado_calculadora(None, None)
        | {"to_symbol": "EUR", "rate": Decimal("1.000000"), "net_asset": Decimal("97.500000")},
    )
    _boton(viewer, "Calcular").click()
    calc = next(w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Fuente" in w.value)
    filas = {f[0]: f[1] for f in _filas_tabla(calc.value)}
    assert filas["Tipo"] == "1,000000 EUR/EUR", "CB-02: las dos patas EUR muestran el par EUR/EUR"
    assert filas["Fuente"] == "EUR se valora por sí mismo, sin fuente externa", (
        "CB-02: la fila Fuente"
    )


def test_fila_fuente_muestra_las_fuentes_sin_repetir(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 6 y CB-02: la fila «Fuente» enlista las fuentes sin repetirlas."""
    viewer = build_transfers_hub(settings)
    casos: list[tuple[str | None, str | None, str | None]] = [
        (SOURCE_COINGECKO, SOURCE_FX, f"{SOURCE_COINGECKO} · {SOURCE_FX}"),
        (SOURCE_COINGECKO, SOURCE_COINGECKO, SOURCE_COINGECKO),
        (None, None, None),
    ]
    for desde, hasta, esperado in casos:
        _parchear_calculo(monkeypatch, _resultado_calculadora(desde, hasta))
        _campo(viewer, "Importe").value = "100"
        _boton(viewer, "Calcular").click()
        calc = next(
            w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Fuente" in w.value
        )
        fila = {f[0]: f[1] for f in _filas_tabla(calc.value)}["Fuente"]
        if esperado is None:
            # CB-02: EUR se valora por sí mismo: la fila existe y no cita fuentes externas.
            assert fila.strip()
            assert SOURCE_FX not in fila
            assert SOURCE_COINGECKO not in fila
        else:
            assert fila == esperado
            assert fila.count(SOURCE_COINGECKO) <= 1


def test_filtros_de_los_listados_siguen_el_patron_estandar(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenarios 7 y 8: grupo estándar de filtros y orden listado → paginación → página."""
    _grabar_listados(monkeypatch)
    viewer = build_transfers_hub(settings)
    grupos = {
        "Envío por transferencia bancaria": [{"Sentido"}, {"Texto"}, {"Desde", "Hasta"}],
        "Envío desde wallet": [{"Cartera"}, {"Contraparte", "Activo"}, {"Desde", "Hasta"}],
    }
    for titulo, campos in grupos.items():
        box = _seccion_box(viewer, titulo)
        grupo = next(
            c
            for c in box.children
            if isinstance(c, widgets.VBox) and FILTER_GROUP_CLASS in c._dom_classes
        )
        filas = [c for c in grupo.children if isinstance(c, widgets.HBox)]
        esperadas = [*campos, {"Aplicar filtros", "Limpiar"}]
        assert len(filas) == len(esperadas), "una fila por función"
        for fila, descripciones in zip(filas, esperadas, strict=True):
            assert FILTER_ROW_CLASS in fila._dom_classes, "cada grupo va en su fila alineada"
            assert {c.description for c in fila.children} == descripciones
        for fila in filas[:-1]:
            for campo in fila.children:
                assert FILTER_FIELD_CLASS in campo._dom_classes, "RF-07: clase de campo del tema"
                assert campo.layout.width == "300px", "RF-07: layout estándar de filtro"
                assert campo.style.description_width == field_style()["description_width"]
        aplicar = _boton_en(box, "Aplicar filtros")
        limpiar = _boton_en(box, "Limpiar")
        primario = button_style("primary")
        neutro = button_style("neutral")
        assert aplicar.icon == "filter", "RF-07: botón primario con icono filter"
        assert aplicar.style.button_color == primario.button_color
        assert limpiar.style.button_color == neutro.button_color, "RF-07: «Limpiar» neutro"

        _, paginacion, pagina, listado = _pie_listado(box)
        hijos = list(box.children)
        assert JOIN_CLASS in paginacion._dom_classes, "RF-08: paginación con JOIN_CLASS"
        assert hijos.index(listado) < hijos.index(paginacion) < hijos.index(pagina), "RF-08"


def test_seccion_banco_explica_y_lista_con_filtro_y_paginacion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-07 y RF-08: sección explicativa con filtro, paginación y sin acciones de envío."""
    grabadas = _grabar_listados(monkeypatch)
    for i in range(1, 16):
        tx = banco(session, dia=date(2026, 5, i), importe=f"{i}.00", direccion="incoming")
        if i <= 3:
            tx.counterparty_name = "Café del centro"
    session.commit()

    viewer = build_transfers_hub(settings)
    box = _seccion_box(viewer, "Envío por transferencia bancaria")
    aviso, paginacion, pagina, listado = _pie_listado(box)

    explicativo = box.children[0]
    assert isinstance(explicativo, widgets.HTML)
    assert len(re.sub(r"<[^>]+>", "", explicativo.value).strip()) > 80, "hay texto explicativo"

    assert len(_filas_tabla(listado.value)) == 10, "diez filas por página"
    assert "Página 1 de 2" in pagina.value
    assert paginacion.children, "los controles de paginación acompañan al listado"

    _campo_en(box, "Texto").value = "Contraparte"
    _campo_en(box, "Desde").value = "2026-05-05"
    _campo_en(box, "Hasta").value = "2026-05-16"
    _boton_en(box, "Aplicar filtros").click()
    filtro, orden, descendente = grabadas["banco"][-1]
    assert filtro == BankTransactionFilter(
        text="Contraparte", date_from=date(2026, 5, 5), date_to=date(2026, 5, 16)
    )
    assert orden == "date" and descendente is True
    assert len(_filas_tabla(listado.value)) == 10, "días 5 a 15 = 11 filas, primera página 10"
    assert "Página 1 de 2" in pagina.value

    _boton_en(box, "»").click()
    assert len(_filas_tabla(listado.value)) == 1
    assert "Página 2 de 2" in pagina.value

    _boton_en(box, "Limpiar").click()
    assert len(_filas_tabla(listado.value)) == 10 and "Página 1 de 2 · 15 filas" in pagina.value

    permitidos = {"Aplicar filtros", "Limpiar", "«", "»", "Sincronizar listado"} | {
        str(n) for n in range(1, 10)
    }
    botones = {b.description for b in _recorrer(box) if isinstance(b, widgets.Button)}
    assert botones <= permitidos, "ningún widget de la sección inicia una transferencia"


def test_seccion_wallet_explica_y_lista_con_filtro_y_paginacion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-07 y RF-08: selector de cartera, filtro, paginación y ningún widget que envíe."""
    grabadas = _grabar_listados(monkeypatch)
    wallet_1 = cartera(session)
    wallet_2 = cartera(session)
    for i in range(1, 13):
        tx = cadena(
            session,
            wallet_1,
            code="ETH_TEST",
            dia=date(2026, 5, i),
            importe="1",
            direccion="incoming",
            simbolo="ETH",
        )
        tx.from_address = (
            "0xdead000000000000000000000000000000000000"
            if i <= 3
            else f"0x000000000000000000000000000000000000{i:02d}"
        )
    for i in range(1, 5):
        cadena(
            session,
            wallet_2,
            code="USDT_TEST",
            dia=date(2026, 5, i),
            importe="2",
            direccion="incoming",
            simbolo="USDT",
        )
    session.commit()

    viewer = build_transfers_hub(settings)
    box = _seccion_box(viewer, "Envío desde wallet")
    aviso, paginacion, pagina, listado = _pie_listado(box)

    explicativo = box.children[0]
    assert isinstance(explicativo, widgets.HTML)
    assert len(re.sub(r"<[^>]+>", "", explicativo.value).strip()) > 80, "hay texto explicativo"

    desplegable = _desplegable(viewer, "Cartera")
    valores = dict(desplegable.options)
    assert wallet_1.alias in valores and wallet_2.alias in valores

    desplegable.value = valores[wallet_2.alias]
    assert grabadas["wallet"][-1][0] == wallet_2.id
    assert len(_filas_tabla(listado.value)) == 4

    desplegable.value = valores[wallet_1.alias]
    assert grabadas["wallet"][-1][0] == wallet_1.id
    assert len(_filas_tabla(listado.value)) == 10, "diez filas por página"
    assert "Página 1 de 2 · 12 filas" in pagina.value

    _boton_en(box, "»").click()
    assert len(_filas_tabla(listado.value)) == 2
    assert "Página 2 de 2" in pagina.value

    _campo_en(box, "Activo").value = "eth_test"
    _campo_en(box, "Contraparte").value = "dead"
    _boton_en(box, "Aplicar filtros").click()
    identificador, filtro, orden, descendente = grabadas["wallet"][-1]
    assert identificador == wallet_1.id
    assert filtro == WalletTransactionFilter(asset="eth_test", counterparty="dead")
    assert orden == "time" and descendente is True
    assert len(_filas_tabla(listado.value)) == 3

    permitidos = {"Aplicar filtros", "Limpiar", "«", "»", "Sincronizar listado"} | {
        str(n) for n in range(1, 10)
    }
    botones = {b.description for b in _recorrer(box) if isinstance(b, widgets.Button)}
    assert botones <= permitidos, "ningún widget de la sección firma ni envía"


def test_listados_vacios_y_errores_de_filtro_saneados(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Estado vacío sin paginación y fallo de filtro saneado conservando filas."""
    _registrar_servicios(monkeypatch)
    viewer = build_transfers_hub(settings)

    banco_box = _seccion_box(viewer, "Envío por transferencia bancaria")
    wallet_box = _seccion_box(viewer, "Envío desde wallet")
    b_aviso, b_paginacion, b_pagina, b_listado = _pie_listado(banco_box)
    w_aviso, w_paginacion, w_pagina, w_listado = _pie_listado(wallet_box)

    assert "cm-empty" in b_listado.value and not b_paginacion.children, "banco sin filas"
    assert "cm-empty" in w_listado.value and not w_paginacion.children, "wallet sin filas"

    for i in range(1, 4):
        banco(session, dia=date(2026, 5, i), importe=f"{i}.00", direccion="incoming")
    session.commit()
    _boton_en(banco_box, "Aplicar filtros").click()
    assert len(_filas_tabla(b_listado.value)) == 3
    assert b_aviso.value == "" and b_paginacion.children

    antes = b_listado.value
    _campo_en(banco_box, "Desde").value = "2026-06-01"
    _campo_en(banco_box, "Hasta").value = "2026-05-01"
    _boton_en(banco_box, "Aplicar filtros").click()
    assert "Error al listar los movimientos bancarios" in b_aviso.value
    assert "El rango de fechas está invertido" in b_aviso.value
    assert b_listado.value == antes, "el listado mantiene lo cargado tras el error"

    wallet = cartera(session)
    for i in range(1, 4):
        cadena(
            session,
            wallet,
            code="ETH_TEST",
            dia=date(2026, 5, i),
            importe="1",
            direccion="incoming",
            simbolo="ETH",
        )
    session.commit()
    _boton(viewer, "Sincronizar banco").click()  # recarga las carteras propias y su listado
    desplegable = _desplegable(viewer, "Cartera")
    assert desplegable.value == wallet.id, "la cartera nueva quedó seleccionada"
    assert len(_filas_tabla(w_listado.value)) == 3

    antes_wallet = w_listado.value
    _campo_en(wallet_box, "Desde").value = "2026-06-01"
    _campo_en(wallet_box, "Hasta").value = "2026-05-01"
    _boton_en(wallet_box, "Aplicar filtros").click()
    assert "Error al listar las transferencias de la cartera" in w_aviso.value
    assert "El rango de fechas está invertido" in w_aviso.value
    assert w_listado.value == antes_wallet, "el listado mantiene lo cargado tras el error"


def test_refresco_reaplica_filtro_y_vuelve_a_primera_pagina(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un refresco de datos reaplica el filtro puesto y vuelve a la primera página."""
    _registrar_servicios(monkeypatch)
    grabadas = _grabar_listados(monkeypatch)
    for i in range(1, 16):
        banco(session, dia=date(2026, 5, i), importe=f"{i}.00", direccion="incoming")
    wallet = cartera(session)
    for i in range(1, 13):
        cadena(
            session,
            wallet,
            code="ETH_TEST",
            dia=date(2026, 5, i),
            importe="1",
            direccion="incoming",
            simbolo="ETH",
        )
    session.commit()

    viewer = build_transfers_hub(settings)
    banco_box = _seccion_box(viewer, "Envío por transferencia bancaria")
    wallet_box = _seccion_box(viewer, "Envío desde wallet")
    _, _, b_pagina, _ = _pie_listado(banco_box)
    _, _, w_pagina, _ = _pie_listado(wallet_box)

    _campo_en(banco_box, "Desde").value = "2026-05-04"
    _boton_en(banco_box, "Aplicar filtros").click()
    assert "Página 1 de 2" in b_pagina.value
    _boton_en(banco_box, "»").click()
    assert "Página 2 de 2" in b_pagina.value

    _campo_en(wallet_box, "Activo").value = "ETH_TEST"
    _boton_en(wallet_box, "Aplicar filtros").click()
    assert "Página 1 de 2 · 12 filas" in w_pagina.value
    _boton_en(wallet_box, "2").click()
    assert "Página 2 de 2" in w_pagina.value

    _boton(viewer, "Sincronizar banco").click()
    filtro_banco = grabadas["banco"][-1]
    assert filtro_banco[0].date_from == date(2026, 5, 4)
    filtro_wallet = grabadas["wallet"][-1]
    assert filtro_wallet[0] == wallet.id and filtro_wallet[1].asset == "ETH_TEST"
    assert "Página 1 de 2 · 12 filas" in b_pagina.value
    assert "Página 1 de 2 · 12 filas" in w_pagina.value


def test_orden_de_las_secciones(settings: Settings, session: Session) -> None:
    """Escenario 5 y RF-05: los seis títulos `<h4>` en el orden pedido, cada uno antes de su caja.
    «Emparejamiento» queda antes que «Alta manual de un movimiento en efectivo» y el botón de pie
    solo existe en las dos secciones de envío.
    """
    viewer = build_transfers_hub(settings)
    hijos = list(viewer.children)
    titulos = [
        (i, re.search(r"<h4>(.*?)</h4>", w.value).group(1))
        for i, w in enumerate(hijos)
        if isinstance(w, widgets.HTML) and "<h4>" in (w.value or "")
    ]
    assert [titulo for _, titulo in titulos] == [
        "Calculadora",
        "Sincronización",
        "Emparejamiento",
        "Alta manual de un movimiento en efectivo",
        "Envío por transferencia bancaria",
        "Envío desde wallet",
    ]
    for i, titulo in titulos:
        caja = hijos[i + 1]
        assert isinstance(caja, widgets.VBox), f"{titulo!r} va seguida de su caja de sección"
        assert "cm-card" in caja._dom_classes
        pie = caja.children[-1]
        if titulo in _PIES_SECCION:
            assert isinstance(pie, widgets.Button)
            assert pie.description == _PIES_SECCION[titulo]
        else:
            assert not isinstance(pie, widgets.Button), f"{titulo!r} no cierra con un botón de pie"


def test_sin_botones_de_pie_retirados(settings: Settings, session: Session) -> None:
    """Escenario 1 y RF-01: no queda ningún botón «Sincronizar patas» ni «Sincronizar candidatos» en
    el árbol, y las cajas de Calculadora, Emparejamiento y Alta manual cierran por su aviso HTML."""
    viewer = build_transfers_hub(settings)
    botones = {w.description for w in _recorrer(viewer) if isinstance(w, widgets.Button)}
    assert "Sincronizar patas" not in botones
    assert "Sincronizar candidatos" not in botones
    for titulo in ("Calculadora", "Emparejamiento", "Alta manual de un movimiento en efectivo"):
        caja = _seccion_box(viewer, titulo)
        assert isinstance(caja.children[-1], widgets.HTML), (
            f"la caja de {titulo!r} cierra por su aviso, no por un botón"
        )


def test_boton_pie_banco_reaplica_filtro_y_vuelve_a_primera_pagina(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El pie de «Envío por transferencia bancaria» sincroniza AIS, recarga `list_transactions`
    con el filtro guardado y vuelve a la página 1; si falla, avisa y conserva el listado."""
    sincronizaciones: list[int] = []

    def sincronizar(self: BankSyncService) -> dict[str, Any]:
        sincronizaciones.append(1)
        return {"sync": {"inserted": 1, "duplicates": 0}}

    monkeypatch.setattr(BankSyncService, "sync_now", sincronizar)
    grabadas = _grabar_listados(monkeypatch)
    for i in range(1, 16):
        banco(session, dia=date(2026, 5, i), importe=f"{i}.00", direccion="incoming")
    session.commit()

    viewer = build_transfers_hub(settings)
    caja = _seccion_box(viewer, "Envío por transferencia bancaria")
    _, _, pagina, listado = _pie_listado(caja)

    _campo_en(caja, "Desde").value = "2026-05-04"
    _boton_en(caja, "Aplicar filtros").click()
    _boton_en(caja, "»").click()
    assert "Página 2 de 2" in pagina.value

    llamadas = len(grabadas["banco"])
    antes = grabadas["banco"][-1][0]
    _pie_seccion(viewer, "Envío por transferencia bancaria").click()
    assert sincronizaciones == [1], "sincroniza AIS como «Sincronizar» del explorador bancario"
    assert len(grabadas["banco"]) == llamadas + 1, "una sola recarga por pulsación"
    assert "Sincronización AIS" in _aviso_de(caja, "Sincronización AIS").value
    filtro, orden, descendente = grabadas["banco"][-1]
    assert filtro == antes, "reaplica el filtro guardado"
    assert filtro.date_from == date(2026, 5, 4)
    assert orden == "date" and descendente is True
    assert "Página 1 de 2" in pagina.value, "vuelve a la primera página"

    # CB-01: un fallo deja el aviso saneado y conserva las filas cargadas.
    def falla_listado(self: BankSyncService, *_a: object, **_k: object) -> None:
        raise ExternalError("el servicio bancario no responde")

    monkeypatch.setattr(BankSyncService, "list_transactions", falla_listado)
    antes_filas = listado.value
    _boton_en(caja, "Sincronizar listado").click()
    aviso = _aviso_de(caja, "Error al recargar los movimientos bancarios")
    assert "el servicio bancario no responde" in aviso.value
    assert listado.value == antes_filas


def test_boton_pie_wallet_reaplica_filtro_y_vuelve_a_primera_pagina(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El pie de «Envío desde wallet» sincroniza la cartera elegida, recarga `wallet_transactions`
    con el filtro guardado y vuelve a la página 1; sin cartera deja el listado vacío y sin error;
    un fallo conserva lo cargado."""
    sincronizaciones: list[int | None] = []

    def sincronizar(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        sincronizaciones.append(wallet_id)
        return [_resultado_red()]

    monkeypatch.setattr(WalletService, "sync_wallet", sincronizar)
    grabadas = _grabar_listados(monkeypatch)

    # CB-02 con la base aún sin carteras: el pie deja el listado vacío y no muestra error.
    viewer_vacio = build_transfers_hub(settings)
    caja_vacia = _seccion_box(viewer_vacio, "Envío desde wallet")
    _, _, _, listado_vacio = _pie_listado(caja_vacia)
    _boton_en(caja_vacia, "Sincronizar listado").click()
    assert sincronizaciones == []
    assert "cm-empty" in listado_vacio.value
    assert not any(
        "Error al" in (w.value or "") for w in caja_vacia.children if isinstance(w, widgets.HTML)
    ), "sin cartera no hay error"

    wallet = cartera(session)
    for i in range(1, 13):
        cadena(
            session,
            wallet,
            code="ETH_TEST",
            dia=date(2026, 5, i),
            importe="1",
            direccion="incoming",
            simbolo="ETH",
        )
    session.commit()

    viewer = build_transfers_hub(settings)
    caja = _seccion_box(viewer, "Envío desde wallet")
    _, _, pagina, listado = _pie_listado(caja)
    _desplegable(viewer, "Cartera").value = wallet.id

    _campo_en(caja, "Activo").value = "ETH_TEST"
    _boton_en(caja, "Aplicar filtros").click()
    _boton_en(caja, "»").click()
    assert "Página 2 de 2" in pagina.value

    llamadas = len(grabadas["wallet"])
    filtro_guardado = grabadas["wallet"][-1][1]
    _pie_seccion(viewer, "Envío desde wallet").click()
    assert sincronizaciones == [wallet.id], "sincroniza la cartera elegida antes de recargar"
    assert "Cartera sincronizada" in _aviso_de(caja, "Cartera sincronizada").value
    assert len(grabadas["wallet"]) == llamadas + 1, "una sola recarga por pulsación"
    identificador, filtro, orden, descendente = grabadas["wallet"][-1]
    assert identificador == wallet.id, "recarga la cartera elegida"
    assert filtro == filtro_guardado, "reaplica el filtro guardado"
    assert filtro.asset == "ETH_TEST"
    assert orden == "time" and descendente is True
    assert "Página 1 de" in pagina.value, "vuelve a la primera página"

    # CB-01: un fallo deja el aviso saneado y conserva las filas cargadas.
    def falla_listado(self: WalletService, *_a: object, **_k: object) -> None:
        raise ExternalError("el RPC no responde")

    monkeypatch.setattr(WalletService, "wallet_transactions", falla_listado)
    antes_filas = listado.value
    _boton_en(caja, "Sincronizar listado").click()
    aviso = _aviso_de(caja, "Error al recargar las transferencias de la cartera")
    assert "el RPC no responde" in aviso.value
    assert listado.value == antes_filas


def test_boton_pie_sincroniza_antes_de_recargar(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Los dos pies «Sincronizar listado» sincronizan como «Sincronizar» del explorador bancario;
    el trío de «Sincronización» conserva su comportamiento sobre las patas."""
    wallet = cartera(session)
    cadena(
        session, wallet, code="ETH_TEST", dia=DIA, importe="1", direccion="incoming", simbolo="ETH"
    )
    banco(session, dia=DIA, importe="120.00", direccion="incoming")
    efectivo(session, dia=DIA, importe="90.00", direccion="outgoing")
    session.commit()
    llamadas = _registrar_servicios(monkeypatch)

    viewer = build_transfers_hub(settings)
    _pie_seccion(viewer, "Envío por transferencia bancaria").click()
    assert llamadas == [("banco",)]
    llamadas.clear()
    _pie_seccion(viewer, "Envío desde wallet").click()
    assert llamadas == [("wallet", wallet.id, None)]
    llamadas.clear()

    # El trío de «Sincronización» sigue sincronizando las patas igual.
    _boton(viewer, "Sincronizar banco").click()
    assert llamadas == [("banco",)]
    llamadas.clear()
    _desplegable(viewer, "Ingreso").value = _pata_wallet(_opciones_wallet(viewer), wallet.alias)
    _desplegable(viewer, "Envío").value = "Efectivo EUR"
    _boton(viewer, "Sincronizar wallet").click()
    assert llamadas == [("wallet", wallet.id, CHAIN)]
    llamadas.clear()
    _boton(viewer, "Sincronizar todo").click()
    assert llamadas == [("banco",), ("wallet", wallet.id, CHAIN)]


def test_pie_wallet_red_fallida_avisa_saneado_y_no_recarga(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7 y RF-11: red `failed` → el aviso del pie muestra el `error_summary` saneado,
    sin el banner de éxito y sin recargar el listado."""
    url = "https://base.gateway.tenderly.co/clave-rpc-secreta"
    wallet = cartera(session)
    cadena(
        session, wallet, code="ETH_TEST", dia=DIA, importe="1", direccion="incoming", simbolo="ETH"
    )
    session.commit()

    def sincronizar(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        return [_resultado_red(status="failed", error_summary=f"429 Client Error ({url})")]

    monkeypatch.setattr(WalletService, "sync_wallet", sincronizar)
    grabadas = _grabar_listados(monkeypatch)

    viewer = build_transfers_hub(settings)
    caja = _seccion_box(viewer, "Envío desde wallet")
    _, _, _, listado = _pie_listado(caja)
    _desplegable(viewer, "Cartera").value = wallet.id

    llamadas = len(grabadas["wallet"])
    antes = listado.value
    _pie_seccion(viewer, "Envío desde wallet").click()

    aviso = html.unescape(_aviso_de(caja, "Fallo al sincronizar la cartera en la red").value)
    assert "429 Client Error" in aviso
    assert "<endpoint>" in aviso
    assert url not in aviso and "clave-rpc-secreta" not in aviso
    assert "Cartera sincronizada" not in _html(caja), "no aparece el banner de éxito"
    assert len(grabadas["wallet"]) == llamadas, "el listado no se recarga"
    assert listado.value == antes, "el listado conserva las filas cargadas"


def test_sincronizar_wallet_seccion_informa_el_fallo_de_la_red(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 8 y RF-11: en la sección «Sincronización» la red fallida informa su error
    saneado en lugar del banner de éxito, y las demás redes continúan."""
    url = "https://rpc.example.org/endpoint-secreto"
    primera, segunda = (cartera(session) for _ in range(2))
    for wallet in (primera, segunda):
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
    visitadas: list[int] = []

    def sincronizar(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        visitadas.append(wallet_id)
        if wallet_id == primera.id:
            return [_resultado_red(status="failed", error_summary=f"timeout contra {url}")]
        return [_resultado_red()]

    monkeypatch.setattr(WalletService, "sync_wallet", sincronizar)
    viewer = build_transfers_hub(settings)
    opciones = _opciones_wallet(viewer)
    _desplegable(viewer, "Ingreso").value = _pata_wallet(opciones, primera.alias)
    _desplegable(viewer, "Envío").value = _pata_wallet(opciones, segunda.alias)

    _boton(viewer, "Sincronizar wallet").click()

    assert visitadas == [primera.id, segunda.id], "las demás redes siguen sincronizándose"
    vista = html.unescape(_html(_seccion_box(viewer, "Sincronización")))
    assert "Fallo al sincronizar la cartera de la red base: timeout contra <endpoint>" in vista
    assert url not in vista and "endpoint-secreto" not in vista
    assert "Cartera de base sincronizada." in vista, "la red completa conserva su banner de éxito"


def test_pie_banco_resume_contadores_ais_en_formato_espanol(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 13 y RF-12: el aviso del pie bancario resume `result["sync"]` con
    `format_sync_counters` (números en formato español), no con el diccionario crudo."""

    def sincronizar(self: BankSyncService) -> dict[str, Any]:
        return {"sync": {"inserted": 1234, "duplicates": 0, "skipped": 5}}

    monkeypatch.setattr(BankSyncService, "sync_now", sincronizar)

    viewer = build_transfers_hub(settings)
    caja = _seccion_box(viewer, "Envío por transferencia bancaria")
    _pie_seccion(viewer, "Envío por transferencia bancaria").click()

    aviso = html.unescape(_aviso_de(caja, "Sincronización AIS").value)
    assert "Sincronización AIS: 1.234 insertados, 0 duplicados, 5 omitidos" in aviso
    assert "inserted" not in aviso and "{" not in aviso, "no se muestra el diccionario crudo"


def test_boton_pie_estilo_y_ubicacion_por_seccion(settings: Settings, session: Session) -> None:
    """Escenario 3 y RF-03: los dos pies de listado cierran su caja con estilo neutro y el layout
    fijado; «Sincronización» no gana un cuarto botón."""
    viewer = build_transfers_hub(settings)
    neutro = button_style("neutral")
    for titulo, descripcion in _PIES_SECCION.items():
        caja = _seccion_box(viewer, titulo)
        pie = caja.children[-1]
        assert isinstance(pie, widgets.Button), f"el último hijo de {titulo!r} es el botón"
        assert pie.description == descripcion
        assert pie.style.button_color == neutro.button_color
        assert pie.layout.width == "auto" and pie.layout.flex == "0 0 auto"

    refrescos = {
        b.description
        for b in _recorrer(_seccion_box(viewer, "Sincronización"))
        if isinstance(b, widgets.Button)
    }
    assert refrescos == {"Sincronizar banco", "Sincronizar wallet", "Sincronizar todo"}, (
        "«Sincronización» mantiene sus tres botones sin cuarto refresco"
    )


def test_cuaderno_markdown_inicial_y_salida_conservada() -> None:
    """RNF-01: markdown inicial, celda final vacía y salida de arranque intacta."""
    orden = orden_de_celdas("transfers_hub")
    assert orden[0] == "markdown", "la primera celda del cuaderno es markdown"
    assert orden[1] == "code", "la celda de arranque sigue al markdown"
    markdowns = celdas_markdown("transfers_hub")
    assert markdowns and markdowns[0].strip(), "la celda markdown tiene texto"
    assert not celdas_de_codigo("transfers_hub")[-1].strip(), "la última celda de código está vacía"
    comprobar_arranque("transfers_hub")
