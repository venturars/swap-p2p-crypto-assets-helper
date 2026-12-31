"""Explorador de carteras: interacción de la UI, presentación y cuaderno.

Los widgets se prueban sin navegador: se localizan en el árbol de ``build_wallet_explorer`` y se
disparan con ``click()`` o asignando ``value``. El servicio real lee la base de pruebas; solo
se simulan la sincronización (sin RPC) y el portapapeles. Los filtros, el orden y los cálculos
están en ``test_wallet_report.py``.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import threading
import time
import warnings
import webbrowser
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_blockchain_sync import EXTERNAL, WALLET_A, WALLET_B, _cfg

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    ExchangeRate,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.service import WalletService
from crypto_manager.ui import clipboard, theme, wallet_explorer
from crypto_manager.ui.theme import (
    FILTER_FIELD_CLASS,
    FILTER_GROUP_CLASS,
    FILTER_ROW_CLASS,
    JOIN_CLASS,
    LINK_CLASS,
    ROW_SELECTED_CLASS,
)
from crypto_manager.ui.wallet_explorer import (
    _transaction_detail,
    build_wallet_explorer,
    render_error,
    render_sync_result,
    render_transactions,
    render_wallet_summary,
)

CHAIN_BASE = 8453
CHAIN_POLYGON = 137
UI_EXPLORADOR = Path(__file__).resolve().parents[1] / "src/crypto_manager/ui/wallet_explorer.py"


def _importados(ruta: Path) -> set[str]:
    """Módulos importados por un fichero: los de ``from`` y los de ``import``."""
    import ast

    nombres: set[str] = set()
    for nodo in ast.walk(ast.parse(ruta.read_text(encoding="utf-8"))):
        if isinstance(nodo, ast.ImportFrom) and nodo.module:
            nombres.add(nodo.module)
        elif isinstance(nodo, ast.Import):
            nombres.update(alias.name for alias in nodo.names)
    return nombres


@pytest.fixture(autouse=True)
def _fx_rate_fijo(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tipo EUR/USD fijo 1:1 en las pruebas de la UI, sin salir a la red."""
    monkeypatch.setattr(
        FrankfurterFxClient,
        "get_rate",
        lambda self, *args, **kwargs: {
            "date": date(2026, 6, 10),
            "base": "EUR",
            "quote": "USD",
            "rate": Decimal("1"),
            "source": "frankfurter",
            "provider": "ecb",
            "cached": True,
        },
    )


CHAIN_ETH = 1
CORTA_A = "0x1111…1111"


def _wallet(session: Session, address: str, label: str, chain_id: int = CHAIN_BASE) -> Wallet:
    wallet = Wallet(
        alias=label,
        address=address,
        display_address=address[:6] + "…" + address[-4:],
        is_active=True,
    )
    session.add(wallet)
    session.flush()
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=chain_id))
    session.flush()
    return wallet


def _tx(
    session: Session,
    wallet: Wallet,
    *,
    code: str,
    direction: str,
    amount: str,
    frm: str,
    to: str,
    day: int,
    chain_id: int = CHAIN_BASE,
) -> Any:
    asset = session.scalars(select(Asset).where(Asset.code == code)).first()
    if asset is None:
        asset = Asset(code=code, name=code, asset_type="crypto", decimals=6)
        session.add(asset)
        session.flush()
        token = Token(
            chain_id=CHAIN_BASE,
            contract_address="0x" + code.lower().encode().hex().ljust(40, "0")[:40],
            original_address="0x" + code.lower().encode().hex().ljust(40, "0")[:40],
            symbol=code,
            decimals=6,
            asset_id=asset.id,
            is_native_issuance=False,
        )
        session.add(token)
        session.flush()
    token = session.scalars(select(Token).where(Token.asset_id == asset.id)).one()
    numero = session.scalar(select(func.count(BlockchainTransaction.id))) + 1
    tx = BlockchainTransaction(
        chain_id=chain_id,
        tx_hash="0x" + format(numero + 1000, "064x"),
        log_index=numero,
        block_number=100 + numero,
        block_timestamp=datetime(2026, 3, day, 12, 0, tzinfo=UTC),
        token_id=token.id,
        asset_id=asset.id,
        wallet_id=wallet.id,
        direction=direction,
        from_address=frm,
        to_address=to,
        amount=Decimal(amount),
        confirmation_status="confirmed",
    )
    session.add(tx)
    session.flush()
    return tx


def _datos(session: Session) -> dict[str, Any]:
    """Alfa (base y polygon) con movimientos propios y una salida interna a Beta (base)."""
    a = _wallet(session, WALLET_A, "Alfa")
    session.add(WalletNetwork(wallet_id=a.id, chain_id=CHAIN_POLYGON))
    b = _wallet(session, WALLET_B, "Beta")
    t_in = _tx(
        session,
        a,
        code="USDC_BASE",
        direction="incoming",
        amount="5",
        frm=EXTERNAL,
        to=WALLET_A,
        day=1,
    )
    t_out = _tx(
        session,
        a,
        code="USDC_BASE",
        direction="outgoing",
        amount="2",
        frm=WALLET_A,
        to=WALLET_B,
        day=2,
    )
    _tx(
        session,
        b,
        code="USDC_BASE",
        direction="incoming",
        amount="2",
        frm=WALLET_A,
        to=WALLET_B,
        day=2,
    )
    t_poly = _tx(
        session,
        a,
        code="USDC_POLYGON",
        direction="incoming",
        amount="7",
        frm=EXTERNAL,
        to=WALLET_A,
        day=3,
        chain_id=CHAIN_POLYGON,
    )
    t_eth = _tx(
        session,
        a,
        code="ETH_BASE",
        direction="incoming",
        amount="1",
        frm=EXTERNAL,
        to=WALLET_A,
        day=4,
    )
    session.commit()
    return {
        "a": a.id,
        "b": b.id,
        "in": t_in.id,
        "out": t_out.id,
        "out_hash": t_out.tx_hash,
        "poly": t_poly.id,
        "eth": t_eth.id,
    }


def _abrir(settings: Settings) -> widgets.VBox:
    """Construye el explorador con la base ya confirmada y la sesión cerrada."""
    return build_wallet_explorer(settings)


def _descendientes(widget: widgets.Widget) -> list[widgets.Widget]:
    hijos = list(getattr(widget, "children", ()))
    return [w for h in hijos for w in [h, *_descendientes(h)]]


def _ctl(widget: widgets.Widget, tipo: type, descripcion: str) -> Any:
    """Primer control del tipo y descripción pedidos, en orden de aparición."""
    return next(
        w
        for w in _descendientes(widget)
        if isinstance(w, tipo) and getattr(w, "description", None) == descripcion
    )


def _textos(widget: widgets.Widget) -> str:
    return " ".join(w.value for w in _descendientes(widget) if isinstance(w, widgets.HTML))


def _textos_de(raices: Any) -> str:
    return " ".join(w.value for w in _descendientes_de(raices) if isinstance(w, widgets.HTML))


def _html_con(widget: widgets.Widget, marca: str) -> str:
    """Texto del primer HTML del árbol que contiene la marca."""
    return next(
        w.value for w in _descendientes(widget) if isinstance(w, widgets.HTML) and marca in w.value
    )


def _detalle(widget: widgets.VBox) -> widgets.VBox:
    """Bloque de detalle: la última caja vertical de la raíz, con su confirmación de copia.

    Desde RF-59 la raíz cierra con la conciliación de tipos, que no aporta ninguna caja
    vertical: el detalle sigue siendo el último VBox de la raíz.
    """
    return next(c for c in reversed(widget.children) if isinstance(c, widgets.VBox))


def _texto_detalle(widget: widgets.VBox) -> str:
    """Texto visible del detalle: cada campo es un widget propio, y Origen y Destino son botones."""
    return " ".join(
        str(w.value) if isinstance(w, widgets.HTML) else str(w.description)
        for w in _descendientes(_detalle(widget))
        if isinstance(w, (widgets.HTML, widgets.Button))
    )


def _lista(widget: widgets.VBox) -> widgets.VBox:
    """Caja de filas de la lista: la primera caja de la raíz que no es el grupo de filtros.

    Desde la selección desde la fila, la raíz también encabeza con `filters_box` (VBox con la
    clase de grupo del tema): se excluye para no confundir sus filas de filtros con las de datos.
    """
    return next(
        c
        for c in list(widget.children)[:-1]
        if isinstance(c, widgets.VBox) and FILTER_GROUP_CLASS not in c._dom_classes
    )


def _filas(widget: widgets.VBox) -> list[widgets.HBox]:
    """Filas de datos de la lista; la cabecera tiene la clase «cm-row-head» y no cuenta."""
    return [
        h
        for h in _lista(widget).children
        if isinstance(h, widgets.HBox) and "cm-row-head" not in h._dom_classes
    ]


def _desde_seccion(widget: widgets.VBox, titulo: str) -> list[widgets.Widget]:
    """Hijos de la raíz posteriores al encabezado de la sección indicada."""
    hijos = list(widget.children)
    idx = next(
        i
        for i, c in enumerate(hijos)
        if isinstance(c, widgets.HTML) and f"<h4>{titulo}</h4>" in c.value
    )
    return hijos[idx + 1 :]


def _descendientes_de(raices: Any) -> Iterator[widgets.Widget]:
    """Recorre los widgets de una lista de raíces y sus descendientes."""
    for raiz in raices:
        yield raiz
        yield from _descendientes_de(getattr(raiz, "children", ()) or ())


def _pagina(widget: widgets.VBox, nombre: str, seccion: str = "Transacciones") -> widgets.Button:
    """Botón de paginación de una sección, por texto ««/»» o por tooltip."""
    return next(
        w
        for w in _descendientes_de(_desde_seccion(widget, seccion))
        if isinstance(w, widgets.Button) and nombre in (w.description, w.tooltip)
    )


def _grupo_paginacion(widget: widgets.VBox, seccion: str = "Transacciones") -> widgets.HBox:
    """Grupo unido de paginación de una sección: la caja con la clase de grupo del tema."""
    return next(
        w
        for w in _descendientes_de(_desde_seccion(widget, seccion))
        if isinstance(w, widgets.HBox) and "cm-join" in w._dom_classes
    )


def _boton_fila(fila: widgets.HBox, descripcion: str) -> widgets.Button:
    """Botón de la fila con esa descripción; la Contraparte va dentro de su celda."""
    return next(
        c
        for c in _descendientes(fila)
        if isinstance(c, widgets.Button) and c.description == descripcion
    )


def _boton_seleccion(fila: widgets.HBox) -> widgets.Button:
    """Control de selección de la fila: «Seleccionar», o «Seleccionado» si ya está elegida."""
    return next(
        c
        for c in _descendientes(fila)
        if isinstance(c, widgets.Button) and c.description in {"Seleccionar", "Seleccionado"}
    )


def _fila_por_hash(widget: widgets.VBox, tx_hash: str) -> widgets.HBox:
    """Fila de la lista cuyo hash abreviado coincide con el pedido."""
    corto = _abrev_de(tx_hash)
    return next(f for f in _filas(widget) if corto in _texto_fila(f))


def _seleccionar_fila(widget: widgets.VBox, tx_hash: str) -> None:
    """Pulsa el control de selección de la fila de ese hash, como haría la persona."""
    _boton_seleccion(_fila_por_hash(widget, tx_hash)).click()


def _hash_de_fila(fila: widgets.HBox) -> str:
    """URL del scanner que lleva la celda Hash de la fila."""
    coincidencia = re.search(r'href="([^"]+)"', _texto_fila(fila))
    assert coincidencia, "La fila enlaza su hash al scanner"
    return coincidencia.group(1)


def _texto_fila(fila: widgets.HBox) -> str:
    return " ".join(w.value for w in _descendientes(fila) if isinstance(w, widgets.HTML))


def _texto_lista(widget: widgets.VBox) -> str:
    """Texto visible de toda la lista, cabecera incluida: HTML y descripciones de botón."""
    return " ".join(
        str(w.value) if isinstance(w, widgets.HTML) else str(w.description)
        for w in _descendientes(_lista(widget))
        if isinstance(w, (widgets.HTML, widgets.Button))
    )


def _cabecera_lista(widget: widgets.VBox) -> str:
    """HTML de la cabecera de la lista: la fila con la clase «cm-row-head» y sus celdas."""
    cabecera = next(
        c
        for c in _lista(widget).children
        if isinstance(c, widgets.HBox) and "cm-row-head" in c._dom_classes
    )
    return " ".join(w.value for w in _descendientes(cabecera) if isinstance(w, widgets.HTML))


def _abrev_de(valor: str) -> str:
    """Forma abreviada de una dirección o hash, como la pinta la UI."""
    return f"{valor[:6]}…{valor[-4:]}"


def _contraparte_completa(session: Session, tx_id: int) -> str:
    """Contraparte completa de una transacción, como la muestra la lista."""
    tx = session.get(BlockchainTransaction, tx_id)
    return tx.to_address if tx.direction == "outgoing" else tx.from_address


def _tras(widget: widgets.Widget, descripcion: str) -> str:
    """Valor de la vista que va justo después del control con esa descripción."""
    hijos = list(widget.children)
    indice = next(i for i, c in enumerate(hijos) if getattr(c, "description", None) == descripcion)
    return hijos[indice + 1].value


def _vista_sincronizacion(widget: widgets.VBox) -> str:
    hijos = list(widget.children)
    return hijos[next(i for i, c in enumerate(hijos) if isinstance(c, widgets.HBox)) + 1].value


def _sin_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_rpc(**_kwargs: object) -> None:
        raise AssertionError("La UI no debe llamar al RPC fuera de la sincronización")

    monkeypatch.setattr(rpc_module, "RpcClient", _no_rpc)


def _resultado(wallet_id: int, chain_id: int) -> dict[str, Any]:
    nombre = {CHAIN_BASE: "base", CHAIN_POLYGON: "polygon"}.get(chain_id, str(chain_id))
    return {
        "wallet_id": wallet_id,
        "chain_id": chain_id,
        "network": nombre,
        "status": "completed",
        "start_block": 0,
        "end_block": 100,
        "records_inserted": 2,
        "records_skipped": 0,
        "error_summary": None,
    }


def test_sincronizar_una_red_llama_solo_a_esa_red(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 1: con una red elegida se sincroniza solo esa red y se refresca la vista."""
    ids = _datos(session)
    session.close()
    llamadas: list[tuple[int, int | None]] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        llamadas.append((wallet_id, chain_id))
        return [_resultado(wallet_id, chain_id or CHAIN_POLYGON)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Red").value = CHAIN_POLYGON

    _ctl(widget, widgets.Button, "Sincronizar cartera").click()

    assert llamadas == [(ids["a"], CHAIN_POLYGON)]
    assert _vista_sincronizacion(widget).count("Sincronización") == 1
    assert "Alfa" in _textos(widget), "Tras sincronizar la vista se refresca"


def test_sincronizar_todas_las_redes_muestra_una_linea_por_red(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 2: «Todas las redes» llama a la cartera elegida y muestra una línea por red."""
    ids = _datos(session)
    otra = _wallet(session, "0x5555555555555555555555555555555555555555", "Ajena", CHAIN_ETH)
    otra_id = otra.id
    session.commit()
    session.close()
    llamadas: list[tuple[int, int | None]] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        llamadas.append((wallet_id, chain_id))
        return [_resultado(wallet_id, CHAIN_BASE), _resultado(wallet_id, CHAIN_POLYGON)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = _abrir(settings)
    assert _ctl(widget, widgets.Dropdown, "Red").value is None

    _ctl(widget, widgets.Button, "Sincronizar cartera").click()

    assert llamadas == [(ids["a"], None)]
    vista = _vista_sincronizacion(widget)
    assert vista.count("Sincronización") == 2
    assert "red base" in vista and "red polygon" in vista
    assert f"chain_id {CHAIN_ETH}<" not in vista
    assert otra_id not in {w for w, _ in llamadas}


def test_cartera_sin_redes_indica_aviso_sin_llamar_al_rpc(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-02: una cartera sin redes no llama al RPC y la interfaz lo indica."""
    sin_redes = Wallet(
        alias="Sin redes",
        address=WALLET_A,
        display_address=WALLET_A[:6] + "…" + WALLET_A[-4:],
        is_active=True,
    )
    session.add(sin_redes)
    session.commit()
    session.close()
    _sin_rpc(monkeypatch)
    widget = _abrir(settings)

    _ctl(widget, widgets.Button, "Sincronizar cartera").click()

    assert "no tiene redes para sincronizar" in _vista_sincronizacion(widget)


# --- Sincronización en segundo plano: no bloqueo, estado, interrupción y fallo -----------------


def _esperar(condicion: Callable[[], bool], mensaje: str, timeout: float = 5.0) -> None:
    """Espera cediendo al sistema: ordena la prueba sin dormir los 30 s del producto."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if condicion():
            return
        time.sleep(0.005)
    raise AssertionError(mensaje)


async def _esperar_async(condicion: Callable[[], bool], mensaje: str, timeout: float = 5.0) -> None:
    """Espera dentro del loop del kernel: los callbacks del despachador pueden ejecutarse."""
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        if condicion():
            return
        await asyncio.sleep(0.005)
    raise AssertionError(mensaje)


def _drenar(ordenes: list[Callable[[], None]]) -> None:
    """Aplica en el hilo principal las órdenes pendientes del hilo de trabajo."""
    _esperar(lambda: bool(ordenes), "el hilo no entregó el cierre")
    while ordenes:
        ordenes.pop(0)()


def test_sincronizar_en_segundo_plano_no_bloquea_el_kernel(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 1: el clic devuelve con la sincronización en curso; los botones reaccionan."""
    _datos(session)
    session.close()
    en_curso = threading.Event()
    seguir = threading.Event()
    ordenes: list[Callable[[], None]] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        en_curso.set()
        assert seguir.wait(5), "la prueba debe dejar terminar el recorrido"
        return [_resultado(wallet_id, chain_id or CHAIN_BASE)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = build_wallet_explorer(settings, main_dispatcher=ordenes.append)
    boton = _ctl(widget, widgets.Button, "Sincronizar cartera")
    interrumpir = _ctl(widget, widgets.Button, "Interrumpir")

    assert interrumpir.layout.display == "none", "«Interrumpir» arranca retirado (ipywidgets 8)"

    boton.click()  # devuelve sin esperar al hilo

    assert en_curso.wait(5), "la sincronización debe avanzar en segundo plano"
    assert boton.disabled is True
    assert interrumpir.disabled is False and interrumpir.layout.display != "none"
    assert "Sincronizando" in _vista_sincronizacion(widget)
    seguir.set()
    _drenar(ordenes)
    assert boton.disabled is False
    assert interrumpir.layout.display == "none" and interrumpir.disabled is True
    assert "Sincronización completada" in _vista_sincronizacion(widget)
    assert "Alfa" in _textos(widget), "el refresco del explorador llega al hilo principal"


def test_estado_periodico_pinta_cifras_del_snapshot(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 2 y CB-04: el estado pinta qué queda con los valores del servicio."""
    _datos(session)
    session.close()
    fase0 = threading.Event()
    fase1 = threading.Event()
    fase2 = threading.Event()
    base = {
        "chain_id": CHAIN_BASE,
        "network": "base",
        "target_block": 100,
        "batch_size": 10,
        "network_position": 1,
        "networks_total": 2,
    }

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        assert progress is not None and cancel_event is not None
        progress({**base, "target_block": None, "last_completed_block": None})  # CB-04
        assert fase0.wait(5)
        progress({**base, "last_completed_block": None})  # objetivo sí, procesados no
        assert fase1.wait(5)
        progress({**base, "last_completed_block": 57})
        assert fase2.wait(5)
        return [_resultado(wallet_id, CHAIN_BASE)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)

    async def _escenario() -> None:
        widget = build_wallet_explorer(settings, sync_progress_interval=0.02)
        boton = _ctl(widget, widgets.Button, "Sincronizar cartera")
        boton.click()
        await _esperar_async(
            lambda: "red 1 de 2" in _vista_sincronizacion(widget),
            "el tick no pintó la posición de red",
        )
        texto = _vista_sincronizacion(widget)
        assert "red base" in texto
        # CB-04: sin objetivo ni completado, el estado no inventa bloques ni lotes.
        assert "objetivo" not in texto
        assert "bloque completado" not in texto
        assert "lotes restantes" not in texto
        fase0.set()
        await _esperar_async(
            lambda: "objetivo 100" in _vista_sincronizacion(widget),
            "el tick no pintó el objetivo",
        )
        texto = _vista_sincronizacion(widget)
        assert "red base" in texto and "red 1 de 2" in texto
        assert "bloque completado" not in texto  # CB-04: sin cifra inventada
        assert "lotes restantes" not in texto, "sin completado no se derivan lotes"
        for marca in ("minuto", "min ", "segundo", "≈", "ETA"):
            assert marca not in texto, f"el estado no debe estimar tiempos: {marca!r}"
        fase1.set()
        await _esperar_async(
            lambda: "lotes restantes: 5" in _vista_sincronizacion(widget),
            "el tick no pintó los lotes restantes",
        )
        assert "bloque completado 57" in _vista_sincronizacion(widget)
        fase2.set()
        await _esperar_async(lambda: not boton.disabled, "el cierre no volvió al hilo principal")
        assert "Sincronización completada" in _vista_sincronizacion(widget)

    asyncio.run(_escenario())


def test_interrumpir_cancela_y_rehabilita_la_sincronizacion(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 3: «Interrumpir» activa el evento y el resultado pinta cancelada y no ejecutada."""
    _datos(session)
    session.close()
    en_curso = threading.Event()
    ordenes: list[Callable[[], None]] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        assert cancel_event is not None
        en_curso.set()
        limite = time.monotonic() + 5
        while not cancel_event.is_set() and time.monotonic() < limite:
            time.sleep(0.01)  # cede entre lotes, como el bucle real de sync_chain
        if not cancel_event.is_set():
            raise AssertionError("el evento de cancelación no llegó al hilo de trabajo")
        return [
            {
                **_resultado(wallet_id, CHAIN_BASE),
                "status": "cancelled",
                "end_block": 57,
                "records_inserted": 1,
            },
            {
                "wallet_id": wallet_id,
                "chain_id": CHAIN_POLYGON,
                "network": "polygon",
                "status": "not_run",
                "start_block": None,
                "end_block": None,
                "records_inserted": 0,
                "records_skipped": 0,
                "error_summary": None,
            },
        ]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = build_wallet_explorer(settings, main_dispatcher=ordenes.append)
    boton = _ctl(widget, widgets.Button, "Sincronizar cartera")
    interrumpir = _ctl(widget, widgets.Button, "Interrumpir")
    boton.click()
    assert en_curso.wait(5)
    assert interrumpir.layout.display != "none", "durante la ejecución se ofrece «Interrumpir»"

    interrumpir.click()
    _drenar(ordenes)

    vista = _vista_sincronizacion(widget)
    assert "Sincronización cancelada" in vista
    assert "Sincronización no ejecutada" in vista
    assert boton.disabled is False
    assert interrumpir.layout.display == "none" and interrumpir.disabled is True


def test_error_del_hilo_se_muestra_saneado_y_rehabilita(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 6: una excepción del hilo pinta render_error saneado y suelta el botón."""
    _datos(session)
    session.close()
    ordenes: list[Callable[[], None]] = []

    def _falla(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        raise RuntimeError("Fallo con api_key=clave-secreta-321 en " + WALLET_A)

    monkeypatch.setattr(WalletService, "sync_wallet", _falla)
    widget = build_wallet_explorer(settings, main_dispatcher=ordenes.append)
    boton = _ctl(widget, widgets.Button, "Sincronizar cartera")

    boton.click()
    _drenar(ordenes)

    vista = _vista_sincronizacion(widget)
    assert "Error al sincronizar la cartera" in vista
    assert "clave-secreta-321" not in vista
    assert WALLET_A not in vista
    assert boton.disabled is False
    assert _ctl(widget, widgets.Button, "Interrumpir").layout.display == "none"


def test_interrumpir_se_oculta_con_layout_display(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RNF-07: la visibilidad de «Interrumpir» es layout.display: oculto, vacío y oculto.

    ``widgets.Button`` no tiene el trait ``visible`` en ipywidgets 8.1.9: construirlo con ese
    argumento se descarta con aviso de traitlets y el botón no se oculta nunca.
    """
    _datos(session)
    session.close()
    en_curso = threading.Event()
    seguir = threading.Event()
    ordenes: list[Callable[[], None]] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        en_curso.set()
        assert seguir.wait(5), "la prueba debe dejar terminar el recorrido"
        return [_resultado(wallet_id, chain_id or CHAIN_BASE)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = build_wallet_explorer(settings, main_dispatcher=ordenes.append)
    boton = _ctl(widget, widgets.Button, "Sincronizar cartera")
    interrumpir = _ctl(widget, widgets.Button, "Interrumpir")

    assert interrumpir.layout.display == "none", "arranca retirado de la fila"

    boton.click()
    assert en_curso.wait(5)
    assert interrumpir.layout.display == "", "durante la ejecución se ofrece"

    seguir.set()
    _drenar(ordenes)
    assert interrumpir.layout.display == "none", "al terminar vuelve a ocultarse"


def test_navegar_durante_la_ejecucion_pinta_el_estado_lanzado(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-03: filtros y cartera funcionan en curso; el cierre solo llega por el despachador.

    El explorador vigila sus propios widgets y anota el hilo de cada cambio: ningún refresco
    puede partir del hilo de trabajo. El resultado final pinta la ejecución lanzada (Alfa) y
    el refresco carga la cartera actualmente seleccionada (Beta).
    """
    ids = _datos(session)
    session.close()
    en_curso = threading.Event()
    seguir = threading.Event()
    ordenes: list[Callable[[], None]] = []
    hilos: list[str] = []

    def _sync(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[Any]:
        assert threading.current_thread().name == "wallet-sync"
        assert progress is not None and cancel_event is not None
        assert wallet_id == ids["a"]
        progress(
            {
                "chain_id": CHAIN_BASE,
                "network": "base",
                "last_completed_block": 57,
                "target_block": 100,
                "batch_size": 10,
                "network_position": 1,
                "networks_total": 2,
            }
        )
        en_curso.set()
        assert seguir.wait(5), "la prueba debe dejar terminar el recorrido"
        return [_resultado(ids["a"], CHAIN_BASE)]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    widget = build_wallet_explorer(settings, main_dispatcher=ordenes.append)
    boton = _ctl(widget, widgets.Button, "Sincronizar cartera")
    selector = _ctl(widget, widgets.Dropdown, "Cartera")

    def _vigilar(_cambio: dict[str, Any]) -> None:
        hilos.append(threading.current_thread().name)

    for w in _descendientes(widget):
        if isinstance(w, widgets.HTML):
            w.observe(_vigilar, names="value")
        elif isinstance(w, widgets.Button):
            w.observe(_vigilar, names="disabled")

    boton.click()
    assert en_curso.wait(5)

    selector.value = ids["b"]
    assert "Beta" in _textos(widget), "el kernel sigue usable durante la ejecución"
    assert len(_filas(widget)) == 2, "la lista muestra los movimientos de Beta"

    seguir.set()
    _esperar(lambda: bool(ordenes), "el hilo no entregó el cierre")
    assert "Sincronización completada" not in _vista_sincronizacion(widget), (
        "el cierre no puede pintarse antes de pasar por el despachador"
    )
    assert boton.disabled is True
    while ordenes:
        ordenes.pop(0)()

    vista = _vista_sincronizacion(widget)
    assert "Sincronización completada" in vista and "red base" in vista
    assert "Beta" in _textos(widget) and "Alfa" not in _textos(widget), (
        "el refresco carga la cartera actualmente seleccionada"
    )
    assert "Valor total en EUR: 4 EUR" in _textos(widget), "el resumen refrescado es el de Beta"
    assert set(hilos) == {threading.main_thread().name}, (
        "ningún widget cambia fuera del hilo principal"
    )


def test_explorador_no_pasa_argumentos_desconocidos_a_los_widgets(
    session: Session, settings: Settings
) -> None:
    """ipywidgets 8 no tiene trait «visible»: construir el explorador no debe avisar.

    Un argumento desconocido se descarta con DeprecationWarning y el widget no cambia de
    aspecto: ocultar «Interrumpir» exige ``layout.display``, como ``btn_abort`` en
    ``accounts_hub.py``.
    """
    _datos(session)
    session.close()
    with warnings.catch_warnings(record=True) as registro:
        warnings.simplefilter("always")
        build_wallet_explorer(settings)
    ajenos = [str(r.message) for r in registro if "unrecognized arguments" in str(r.message)]
    assert ajenos == []


def test_render_sync_result_etiquetas_cancelada_y_no_ejecutada() -> None:
    """RF-06: los estados nuevos salen con su etiqueta sin inventar recuentos."""
    texto = render_sync_result(
        [
            {
                "wallet_id": 1,
                "chain_id": CHAIN_BASE,
                "network": "base",
                "status": "cancelled",
                "start_block": 0,
                "end_block": 57,
                "records_inserted": 1,
                "records_skipped": 0,
                "error_summary": None,
            },
            {
                "wallet_id": 1,
                "chain_id": CHAIN_POLYGON,
                "network": "polygon",
                "status": "not_run",
                "start_block": None,
                "end_block": None,
                "records_inserted": 0,
                "records_skipped": 0,
                "error_summary": None,
            },
        ]
    )

    assert "Sincronización cancelada" in texto
    assert "Sincronización no ejecutada" in texto
    assert "Bloques: 0 a 57" in texto
    assert "Bloques: — a —" in texto


def test_copiar_direccion_completa_y_confirma(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 3: se copia la dirección completa y la confirmación muestra la abreviada."""
    _datos(session)
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)

    _ctl(widget, widgets.Button, "Copiar dirección").click()

    assert copiados == [WALLET_A]
    confirmacion = _html_con(widget, "Dirección copiada")
    assert f"Dirección copiada: {CORTA_A}" in confirmacion
    assert WALLET_A not in confirmacion


def test_copia_sin_portapapeles_muestra_error(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-07: sin herramienta de portapapeles, un aviso saneado y la dirección abreviada visible."""
    _datos(session)
    session.close()

    def _sin_herramienta(_texto: str) -> None:
        raise RuntimeError("No hay una herramienta de portapapeles disponible en este sistema.")

    monkeypatch.setattr(wallet_explorer, "copy_text", _sin_herramienta)
    widget = _abrir(settings)

    _ctl(widget, widgets.Button, "Copiar dirección").click()

    aviso = _html_con(widget, "Error al copiar la dirección")
    assert "No hay una herramienta de portapapeles" in aviso
    assert WALLET_A not in aviso


def test_ui_usa_la_copia_del_modulo_compartido() -> None:
    """RNF-05: la UI usa ``copy_text`` del módulo compartido, sin dependencias nuevas."""
    assert wallet_explorer.copy_text is clipboard.copy_text


def test_detalle_muestra_transaccion_completa(session: Session, settings: Settings) -> None:
    """Escenario 7: el detalle de una salida interna muestra todos sus campos completos."""
    ids = _datos(session)
    session.close()
    widget = _abrir(settings)

    _seleccionar_fila(widget, ids["out_hash"])

    detalle = _texto_detalle(widget)
    assert ids["out_hash"] in detalle
    assert WALLET_A in detalle and WALLET_B in detalle
    assert "2026-03-02 13:00" in detalle
    assert "USDC_BASE" in detalle
    assert "enviada" in detalle
    assert "interna entre carteras propias" in detalle
    assert "Valor en USD" not in detalle and " EUR" not in detalle


def test_detalle_no_muestra_valoracion(session: Session, settings: Settings) -> None:
    """El detalle de la transacción no repite valoración: solo la cabecera de saldos."""
    ids = _datos(session)
    hash_eth = session.get(BlockchainTransaction, ids["eth"]).tx_hash
    session.close()
    widget = _abrir(settings)

    _seleccionar_fila(widget, hash_eth)

    detalle = _texto_detalle(widget)
    assert "sin valor" not in detalle and "Valor en USD" not in detalle


def test_lista_muestra_direcciones_abreviadas_y_filtra_por_moneda(
    session: Session, settings: Settings
) -> None:
    """RNF-04 y RF-05: la lista abrevia direcciones y el filtro deja solo la moneda elegida."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    assert len(_filas(widget)) == 4

    _ctl(widget, widgets.Dropdown, "Moneda").value = "USDC_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    lista = _texto_lista(widget)
    assert EXTERNAL not in lista and WALLET_B not in lista
    assert "0x9999…9999" in lista
    assert len(_filas(widget)) == 2


def test_fecha_no_valida_no_cambia_la_lista(session: Session, settings: Settings) -> None:
    """CB-04: un filtro no válido muestra el aviso y deja la lista como estaba."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Moneda").value = "USDC_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()
    filas_antes = len(_filas(widget))
    detalle_antes = _texto_detalle(widget)

    _ctl(widget, widgets.Text, "Desde").value = "2026-13-01"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    assert "Desde: fecha no válida" in _html_con(widget, "fecha no válida")
    assert len(_filas(widget)) == filas_antes, "CB-04: la lista queda como estaba"
    assert _texto_detalle(widget) == detalle_antes, "CB-04: el detalle queda como estaba"
    assert ROW_SELECTED_CLASS in _filas(widget)[0]._dom_classes, "CB-04: la selección no cambia"


def test_limpiar_restaura_la_lista_completa(session: Session, settings: Settings) -> None:
    """Los filtros se limpian y la lista vuelve a mostrar todas las transacciones."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Moneda").value = "ETH_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()
    assert len(_filas(widget)) == 1

    _ctl(widget, widgets.Button, "Limpiar").click()

    assert len(_filas(widget)) == 4


def test_volumen_cambia_de_periodo(session: Session, settings: Settings) -> None:
    """Escenario 8: el periodo del volumen se cambia desde su selector."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    assert "2026-03-01" in _tras(widget, "Periodo")

    _ctl(widget, widgets.Dropdown, "Periodo").value = "year"

    assert "2026-01-01" in _tras(widget, "Periodo")


def test_error_se_muestra_saneado(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 10: un error de carga llega saneado, sin secreto y con la dirección abreviada."""
    _datos(session)
    session.close()
    secreto = "api_key=clave-secreta-123"

    def _falla(self: WalletService, wallet_id: int) -> None:
        raise RuntimeError(f"Fallo al leer {WALLET_A} con {secreto}")

    monkeypatch.setattr(WalletService, "wallet_summary", _falla)

    widget = _abrir(settings)

    texto = _textos(widget)
    assert "Error al cargar la cartera" in texto
    assert "clave-secreta-123" not in texto
    assert WALLET_A not in texto
    assert CORTA_A in texto


def test_render_error_acepta_la_accion_pedida() -> None:
    texto = render_error(RuntimeError("token=clave-456"), "aplicar el filtro")

    assert "Error al aplicar el filtro" in texto
    assert "clave-456" not in texto


def test_render_escapa_valores_de_la_base(session: Session, settings: Settings) -> None:
    """RNF-03: alias, red, contraparte y hash se escapan antes de pintarse."""
    a = _wallet(session, WALLET_A, "<script>x</script>")
    _tx(
        session,
        a,
        code="USDC_BASE",
        direction="incoming",
        amount="1",
        frm="<b>x</b>",
        to=WALLET_A,
        day=1,
    )
    session.commit()
    servicio = WalletService(session, _cfg(settings))

    resumen = render_wallet_summary(servicio.wallet_summary(a.id))
    lista = render_transactions(servicio.wallet_transactions(a.id))
    fila_detalle = servicio.wallet_transactions(a.id)[0]
    bloque = _transaction_detail(fila_detalle, lambda *_: None)
    detalle = " ".join(w.value for w in _descendientes(bloque) if isinstance(w, widgets.HTML))

    assert "<script>x</script>" not in resumen
    assert "&lt;script&gt;x&lt;/script&gt;" in resumen
    assert "<b>x</b>" not in lista and "&lt;b&gt;x&lt;/b&gt;" in lista
    assert "<b>x</b>" not in detalle
    # Origen y Destino son botones: su descripción es texto plano, no HTML.
    origen = _ctl(bloque, widgets.Button, "<b>x</b>")
    assert origen.description == "<b>x</b>"


def test_actividad_y_sincronizacion_en_cabecera(session: Session, settings: Settings) -> None:
    """Escenario 9: primera y última actividad, y estado por red o «no ejecutada»."""
    a = _datos(session)["a"]
    session.add(
        SyncHistory(
            source_type="blockchain",
            target="base",
            status="completed",
            end_block=100,
            finished_at=datetime(2026, 3, 1, 12, tzinfo=UTC),
        )
    )
    session.commit()
    servicio = WalletService(session, _cfg(settings))

    texto = render_wallet_summary(servicio.wallet_summary(a))

    assert "Primera: 2026-03-01 13:00" in texto
    assert "Última: 2026-03-04 13:00" in texto
    assert "base: completada · bloque final 100 · 2026-03-01 13:00" in texto
    assert "polygon: no ejecutada" in texto


def test_saldo_negativo_se_muestra_en_cero_con_aviso(session: Session, settings: Settings) -> None:
    """Si faltan eventos anteriores, la vista nunca muestra saldo negativo y avisa."""
    a = _datos(session)["a"]
    resumen = WalletService(session, _cfg(settings)).wallet_summary(a)
    activo = resumen["by_network"][0]["assets"][0]
    activo["saldo"] = Decimal("-0.000020")
    activo["eur_value"] = Decimal("-0.000020")
    resumen["eur_total"] = Decimal("-0.000020")

    texto = render_wallet_summary(resumen)

    assert "Historial incompleto" in texto
    assert "-0.000020" not in texto
    assert "<td>0</td>" in texto
    assert "<td>0 EUR</td>" in texto


def test_build_wallet_explorer_sin_carteras(settings: Settings) -> None:
    widget = build_wallet_explorer(settings)

    assert isinstance(widget, widgets.VBox)
    textos = [c.value for c in widget.children if isinstance(c, widgets.HTML)]
    assert any("No hay carteras propias" in t for t in textos)


def test_build_wallet_explorer_cambia_de_cartera(session: Session, settings: Settings) -> None:
    a = _wallet(session, WALLET_A, "Alfa")
    b = _wallet(session, WALLET_B, "Beta")
    _tx(
        session,
        a,
        code="USDC_BASE",
        direction="incoming",
        amount="3",
        frm=EXTERNAL,
        to=WALLET_A,
        day=1,
    )
    _tx(
        session,
        b,
        code="USDC_BASE",
        direction="incoming",
        amount="8",
        frm=EXTERNAL,
        to=WALLET_B,
        day=1,
    )
    session.commit()
    ids = {"a": a.id, "b": b.id}
    session.close()
    widget = _abrir(settings)
    selector = _ctl(widget, widgets.Dropdown, "Cartera")
    assert selector.value == ids["a"]
    assert "Alfa" in _textos(widget)

    selector.value = ids["b"]

    texto = _textos(widget)
    assert "Beta" in texto
    assert "Valor total en EUR: 8 EUR" in texto


def test_ui_no_importa_modelos_ni_web3() -> None:
    def _imports(path: Path) -> list[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modulos: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modulos.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modulos.append(node.module)
        return modulos

    ui_dir = Path(wallet_explorer.__file__).parent
    prohibidos = ("crypto_manager.models", "crypto_manager.blockchain", "crypto_manager.banking")
    for fichero in sorted(ui_dir.glob("*.py")):
        for modulo in _imports(fichero):
            assert not modulo.startswith(prohibidos), f"{fichero.name} importa {modulo}"
            assert modulo.split(".")[0] != "web3", f"{fichero.name} importa web3"


def test_cuaderno_explorador_tiene_una_celda_de_arranque() -> None:
    ruta = Path(wallet_explorer.__file__).with_suffix(".ipynb")
    cuaderno = json.loads(ruta.read_text(encoding="utf-8"))
    fuentes = [
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "code"
    ]
    # La persona puede añadir celdas vacías al ejecutar el cuaderno: basta con una celda de arranque.
    arranques = [f for f in fuentes if "show_wallet_explorer()" in f]
    assert arranques, "El cuaderno debe tener una celda que llame a show_wallet_explorer()"
    assert "from crypto_manager.ui import show_wallet_explorer" in arranques[0]


def test_cuaderno_usa_tema_y_texto_actual(settings: Settings) -> None:
    """Escenario 11: la vista incluye el tema compartido y el texto describe la vista actual."""
    ruta = Path(wallet_explorer.__file__).with_suffix(".ipynb")
    cuaderno = json.loads(ruta.read_text(encoding="utf-8"))
    presentacion = "".join(
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "markdown"
    )
    for actual in ("Sincronizar cartera", "Copiar dirección", "volumen", "detalle"):
        assert actual in presentacion
    for retirado in ("Contrapartes", "mayor importe", "sin vincular"):
        assert retirado not in presentacion

    widget = build_wallet_explorer(settings)

    assert isinstance(widget.children[0], widgets.HTML)
    assert widget.children[0].value == theme.style_tag().value


# Criterio de presentación del explorador: copia directa en la lista, paginación, detalle separado y scanner.


def _acciones_copiar(widget: widgets.Widget) -> list[widgets.Button]:
    """Botones de copia del explorador: los enlaces subrayados y la acción compacta «⧉»."""
    return [
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.Button) and LINK_CLASS in w._dom_classes
    ]


def _sin_copias_retiradas(widget: widgets.Widget) -> None:
    """Revisión 3: no quedan «Copiar contraparte», «Copiar hash», «Copiar origen» ni «Copiar destino»."""
    retirados = {"Copiar contraparte", "Copiar hash", "Copiar origen", "Copiar destino"}
    descripciones = {
        str(w.description) for w in _descendientes(widget) if isinstance(w, widgets.Button)
    }
    assert not descripciones & retirados, f"Quedan acciones retiradas: {descripciones & retirados}"
    assert "Copiar hash" not in _textos(widget)


def test_contraparte_de_la_lista_es_enlace_abreviado_que_copia_completa(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión 3, escenario 1: la Contraparte es un valor abreviado subrayado que copia la dirección."""
    ids = _datos(session)
    completas = {
        tx.id: (tx.to_address if tx.direction == "outgoing" else tx.from_address)
        for tx in session.scalars(
            select(BlockchainTransaction).where(BlockchainTransaction.wallet_id == ids["a"])
        )
    }
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    _sin_copias_retiradas(widget)

    contrapartes = [
        w
        for w in _descendientes(_lista(widget))
        if isinstance(w, widgets.Button) and LINK_CLASS in w._dom_classes
    ]
    assert len(contrapartes) == len(_filas(widget)), "Una contraparte clicable por fila"
    for boton in contrapartes:
        assert boton.description in {_abrev_de(v) for v in completas.values()}, "Forma abreviada"
        assert boton.style.button_color is None, "El enlace no lleva estilo de botón"
    for boton in contrapartes:
        boton.click()

    assert set(copiados) == set(completas.values())
    assert all(len(v) > 20 for v in copiados), "Ningún enlace copia la forma abreviada"


def test_hash_de_la_lista_no_tiene_boton_de_copia(session: Session, settings: Settings) -> None:
    """Revisión 3, escenario 1: la celda del Hash enlaza al scanner y no lleva acción de copia."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    lista_botones = [w for w in _descendientes(_lista(widget)) if isinstance(w, widgets.Button)]
    assert all(b.description not in {"⧉", "Copiar hash"} for b in lista_botones)
    assert 'target="_blank"' in _texto_lista(widget)


def test_detalle_origen_destino_copian_valor_completo(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión 3, escenario 2: Origen y Destino son celdas clicables que copian el valor completo."""
    ids = _datos(session)
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    _seleccionar_fila(widget, ids["out_hash"])

    origen = _ctl(_detalle(widget), widgets.Button, WALLET_A)
    destino = _ctl(_detalle(widget), widgets.Button, WALLET_B)
    assert LINK_CLASS in origen._dom_classes and LINK_CLASS in destino._dom_classes
    origen.click()
    destino.click()

    assert copiados == [WALLET_A, WALLET_B]
    _sin_copias_retiradas(widget)


def test_detalle_hash_conserva_scanner_y_copia_compacta(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión 3, escenario 2: el Hash enlaza al scanner y «⧉» copia el hash completo."""
    ids = _datos(session)
    hash_salida = session.get(BlockchainTransaction, ids["out"]).tx_hash
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    _seleccionar_fila(widget, hash_salida)

    detalle = _texto_detalle(widget)
    assert f'href="https://basescan.org/tx/{hash_salida}"' in detalle
    visible = re.sub(r'href="[^"]*"', "", detalle)
    assert _abrev_de(hash_salida) in visible, "El hash del detalle va abreviado"
    assert hash_salida not in visible, "El hash completo no se pinta como texto"
    compacta = _ctl(_detalle(widget), widgets.Button, "⧉")
    assert LINK_CLASS in compacta._dom_classes
    assert compacta.tooltip == "Copiar hash completo"
    compacta.click()

    assert copiados == [hash_salida]
    _sin_copias_retiradas(widget)


def _dieciseis_transacciones(session: Session) -> dict[str, Any]:
    """Datos base de Alfa más doce entradas: dieciséis transacciones en la cartera de Alfa."""
    ids = _datos(session)
    cartera = session.get(Wallet, ids["a"])
    for indice in range(12):
        _tx(
            session,
            cartera,
            code="USDC_BASE",
            direction="incoming",
            amount="1",
            frm=EXTERNAL,
            to=WALLET_A,
            day=indice % 28 + 1,
        )
    session.commit()
    return ids


def test_lista_pagina_de_10_con_navegacion(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: 16 transacciones dan dos páginas de 10 y 6 filas."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)

    assert len(_filas(widget)) == 10
    assert "Página 1 de 2" in _textos(widget)
    filas = _filas(widget)
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in filas) == 1, "Una sola fila resaltada"
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes

    _pagina(widget, "»").click()

    filas = _filas(widget)
    assert len(filas) == 6
    assert "Página 2 de 2" in _textos(widget)
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes, "RF-03: gana la primera fila de la página"

    _pagina(widget, "«").click()

    assert len(_filas(widget)) == 10


def test_paginacion_agrupada_estilo_daisyui(session: Session, settings: Settings) -> None:
    """Escenario 3: grupo «join», página activa resaltada y extremos deshabilitados."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)

    grupo = _grupo_paginacion(widget)
    botones = [w for w in _descendientes(grupo) if isinstance(w, widgets.Button)]
    assert botones, "El grupo de paginación tiene controles"
    assert all("cm-join-item" in b._dom_classes for b in botones)
    activos = [b for b in botones if "cm-join-active" in b._dom_classes]
    assert [b.description for b in activos] == ["1"]
    assert _pagina(widget, "«").disabled is True, "Anterior queda deshabilitado en la primera"
    assert _pagina(widget, "»").disabled is False

    _pagina(widget, "»").click()

    grupo = _grupo_paginacion(widget)
    botones = [w for w in _descendientes(grupo) if isinstance(w, widgets.Button)]
    activos = [b for b in botones if "cm-join-active" in b._dom_classes]
    assert [b.description for b in activos] == ["2"]
    assert _pagina(widget, "«").disabled is False
    assert _pagina(widget, "»").disabled is True, "Siguiente queda deshabilitado en la última"
    assert len(_filas(widget)) == 6


def test_cabecera_sin_subtitulo_de_saldos_ni_de_red(session: Session, settings: Settings) -> None:
    """Revisión escenario 1: la cabecera no muestra el subtítulo de saldos ni el de la red."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    cabecera = _html_con(widget, "Explorador de carteras")
    assert cabecera == '<div class="cm-header"><h3>Explorador de carteras</h3></div>'
    todo = _textos(widget)
    for retirado in (
        "Saldos, valores USD, transacciones y actividad de una cartera propia",
        "Valor USD",
        "Solo la sincronización consulta la red",
    ):
        assert retirado not in todo


def test_copias_de_la_vista_son_enlaces_que_copian_valor_completo(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión 3: los enlaces de copia de la lista y del detalle copian valores completos."""
    ids = _dieciseis_transacciones(session)
    completos: set[str] = set()
    for tx in session.scalars(
        select(BlockchainTransaction).where(BlockchainTransaction.wallet_id == ids["a"])
    ):
        completos.add(tx.tx_hash)
        completos.add(tx.to_address if tx.direction == "outgoing" else tx.from_address)
    completos.update({WALLET_A, WALLET_B})
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    _sin_copias_retiradas(widget)

    enlaces = _acciones_copiar(widget)
    assert enlaces, "Hay enlaces de copia"
    for enlace in enlaces:
        assert enlace.style.button_color is None, "El enlace no lleva estilo de botón"
    for enlace in enlaces:
        if not enlace.disabled:
            enlace.click()

    assert copiados, "Al pulsar los enlaces se copia"
    assert set(copiados) <= completos, "Se copian valores completos de la base"
    assert all(len(v) > 20 for v in copiados), "Ningún enlace copia la forma abreviada"
    assert "Copiado" in _html_con(_detalle(widget), "Copiado")


def test_paginacion_no_muestra_textos_anterior_siguiente() -> None:
    """Revisión escenario 3: la paginación usa « y » con tooltip, no los textos «Anterior» ni «Siguiente»."""
    texto = Path(wallet_explorer.__file__).read_text(encoding="utf-8")
    assert 'description="«"' in texto and 'description="»"' in texto
    assert 'tooltip="Anterior"' in texto and 'tooltip="Siguiente"' in texto
    assert 'description="Anterior"' not in texto and 'description="Siguiente"' not in texto


def test_lista_pagina_de_10_con_navegacion_de_tooltip(session: Session, settings: Settings) -> None:
    """Revisión escenario 3: los controles de página se localizan por tooltip."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)

    assert _pagina(widget, "Anterior").disabled is True
    assert _pagina(widget, "Siguiente").disabled is False
    _pagina(widget, "Siguiente").click()
    assert len(_filas(widget)) == 6


def test_lista_sin_columnas_de_tipo_ni_sentido(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: la cabecera de la lista no tiene columna de tipo ni de sentido."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    cabeceras = re.findall(r'<div class="cm-cell">(.*?)</div>', _cabecera_lista(widget))

    assert cabeceras == ["", "Fecha", "Red", "Moneda", "Importe", "Contraparte", "Hash"]
    assert "Tipo" not in cabeceras and "Sentido" not in cabeceras


def test_detalle_queda_en_bloque_separado_de_la_lista(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: el detalle es un bloque propio, con espacio y tarjeta con borde."""
    ids = _datos(session)
    session.close()
    widget = _abrir(settings)
    _seleccionar_fila(widget, ids["out_hash"])

    bloque = _detalle(widget)
    espacio = str(bloque.layout.margin or "0").split()[0]

    assert isinstance(bloque, widgets.VBox)
    assert espacio not in ("0", "0px"), "El detalle debe separarse de la lista"
    textos_bloque = [w.value for w in _descendientes(bloque) if isinstance(w, widgets.HTML)]
    tarjetas = [w for w in _descendientes(bloque) if "cm-card" in w._dom_classes]
    assert tarjetas, "El detalle va en una tarjeta con borde"
    assert "Detalle de la transacción" in _texto_detalle(widget)
    assert not any("Contraparte" in t for t in textos_bloque), "La lista no está dentro del bloque"


def test_hash_de_la_lista_enlaza_al_scanner_de_su_red(session: Session, settings: Settings) -> None:
    """Revisión escenario 3: el hash de Base y el de Polygon enlazan a su scanner."""
    ids = _datos(session)
    hash_base = session.get(BlockchainTransaction, ids["out"]).tx_hash
    hash_polygon = session.get(BlockchainTransaction, ids["poly"]).tx_hash
    session.close()
    widget = _abrir(settings)

    lista = _texto_lista(widget)

    assert f'href="https://basescan.org/tx/{hash_base}"' in lista
    assert f'href="https://polygonscan.com/tx/{hash_polygon}"' in lista
    assert 'target="_blank"' in lista and 'rel="noopener noreferrer"' in lista
    assert hash_base not in re.sub(r'href="[^"]*"', "", lista), "El texto visible va abreviado"


def test_hash_del_detalle_enlaza_sin_abrir_nada(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión escenario 3: el enlace del detalle no abre pestañas ni scripts automáticamente."""
    ids = _datos(session)
    hash_polygon = session.get(BlockchainTransaction, ids["poly"]).tx_hash
    session.close()
    abiertos: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *_a, **_k: abiertos.append(url) or True)
    widget = _abrir(settings)

    _seleccionar_fila(widget, hash_polygon)

    detalle = _texto_detalle(widget)
    assert f'href="https://polygonscan.com/tx/{hash_polygon}"' in detalle
    assert abiertos == []
    for html_vista in (detalle, _texto_lista(widget)):
        bajo = html_vista.lower()
        assert "<script" not in bajo and "window.open" not in bajo and "onclick" not in bajo


def test_render_transactions_escapa_url_y_hash_sin_scanner() -> None:
    """Revisión escenario 3: la URL y el hash se escapan; sin URL válida no hay enlace."""
    fila = {
        "occurred_at": datetime(2026, 3, 1, 12, 0, tzinfo=UTC),
        "network": "base",
        "asset": "USDC_BASE",
        "amount": Decimal("1"),
        "direction": "recibida",
        "from_address": WALLET_B,
        "to_address": WALLET_A,
        "tx_hash": "<b>h</b>",
        "explorer_tx_url": 'https://basescan.org/tx/x" onmouseover="alert(1)',
    }

    con_url = render_transactions([fila])
    sin_url = render_transactions([{**fila, "explorer_tx_url": None}])

    assert 'onmouseover="alert(1)' not in con_url
    assert "&quot; onmouseover=" in con_url
    assert "<b>h</b>" not in con_url and "&lt;b&gt;h&lt;/b&gt;" in con_url
    assert "<a " not in sin_url and "&lt;b&gt;h&lt;/b&gt;" in sin_url


def test_contraparte_de_la_fila_confirma_forma_abreviada(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión 3: copiar la contraparte de la fila confirma solo la forma abreviada."""
    ids = _datos(session)
    primera = session.scalars(
        select(BlockchainTransaction)
        .where(BlockchainTransaction.wallet_id == ids["a"])
        .order_by(BlockchainTransaction.block_timestamp.desc())
    ).first()
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    contraparte = _contraparte_completa(session, primera.id)
    fila = _filas(widget)[0]

    _boton_fila(fila, _abrev_de(contraparte)).click()

    assert copiados == [contraparte]
    confirmacion = _html_con(_detalle(widget), "Copiado (contraparte)")
    assert _abrev_de(contraparte) in confirmacion
    assert contraparte not in confirmacion
    assert ROW_SELECTED_CLASS in _filas(widget)[0]._dom_classes, (
        "CB-02: copiar no mueve la selección"
    )


def test_contraparte_vacia_no_ofrece_copia(session: Session, settings: Settings) -> None:
    """CB-02: una fila sin contraparte muestra «sin dirección» y su enlace está desactivado."""
    a = _wallet(session, WALLET_A, "Alfa")
    _tx(
        session,
        a,
        code="USDC_BASE",
        direction="incoming",
        amount="1",
        frm=None,
        to=WALLET_A,
        day=1,
    )
    session.commit()
    session.close()
    widget = _abrir(settings)

    fila = _filas(widget)[0]

    assert _boton_fila(fila, "sin dirección").disabled is True
    assert ROW_SELECTED_CLASS in fila._dom_classes, (
        "CB-03: la fila sin contraparte viene seleccionada"
    )
    _boton_seleccion(fila).click()
    assert "Detalle de la transacción" in _texto_detalle(widget)
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in _filas(widget)) == 1
    _sin_copias_retiradas(widget)


def test_detalle_inicial_muestra_primera_transaccion(session: Session, settings: Settings) -> None:
    """RF-03 y escenario 2: al cargar, la primera fila va resaltada y abierta sin pulsar nada."""
    _datos(session)
    session.close()

    widget = _abrir(settings)

    filas = _filas(widget)
    assert len(filas) == 4
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in filas) == 1, "Una sola fila resaltada"
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes
    assert _boton_seleccion(filas[0]).description == "Seleccionado"
    detalle = _texto_detalle(widget)
    assert _hash_de_fila(filas[0]) in detalle, "El detalle coincide con la fila resaltada"
    assert "Sin transacción" not in detalle


def test_lista_vacia_no_muestra_detalle(session: Session, settings: Settings) -> None:
    """CB-04: si los filtros dejan la lista vacía, no hay detalle ni paginación."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Text, "Importe").value = "999"

    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    assert len(_filas(widget)) == 0
    assert "No hay transacciones" in _texto_lista(widget)
    assert not [w for w in _descendientes(_lista(widget)) if isinstance(w, widgets.Button)], (
        "Sin filas no hay controles de selección"
    )
    assert "Sin transacción" in _html_con(_detalle(widget), "Sin transacción")
    transacciones = _descendientes_de(_desde_seccion(widget, "Transacciones"))
    assert not any(
        isinstance(w, widgets.Button) and w.tooltip == "Siguiente" for w in transacciones
    )
    assert not any(isinstance(w, widgets.Button) and w.tooltip == "Anterior" for w in transacciones)


# Comportamiento: «Copiar dirección» es un botón y «Sincronizar cartera» no se corta.


def test_copiar_direccion_es_boton_junto_a_sincronizar_sin_recorte(
    session: Session, settings: Settings
) -> None:
    """Revisión 3, escenario 3: «Copiar dirección» es un botón y «Sincronizar cartera» no recorta su texto."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    copiar = _ctl(widget, widgets.Button, "Copiar dirección")
    sincronizar = _ctl(widget, widgets.Button, "Sincronizar cartera")

    assert LINK_CLASS not in copiar._dom_classes, "Copiar dirección no es un enlace"
    assert copiar.style.button_color is not None, "Copiar dirección lleva estilo de botón"
    assert sincronizar.layout.min_width == "max-content", "El ancho mínimo sigue al texto"
    assert sincronizar.layout.flex == "0 0 auto", "El botón no se comprime en la fila"
    fila = next(
        h
        for h in _descendientes(widget)
        if isinstance(h, widgets.HBox) and any(c is sincronizar for c in h.children)
    )
    assert any(c is copiar for c in fila.children), "Copiar dirección va junto a Sincronizar"


# Composición de la vista: paginación debajo de la lista, separación de filtros y relleno de celdas.


def _regla_css(selector: str) -> str:
    """Cuerpo de la regla del tema para ese selector exacto."""
    coincidencia = re.search(re.escape(selector) + r"\s*\{([^}]*)\}", theme.CSS)
    assert coincidencia, f"El tema no define {selector}"
    return coincidencia.group(1)


def _es_cabecera_lista(widget: widgets.Widget) -> bool:
    return isinstance(widget, widgets.HBox) and "cm-row-head" in widget._dom_classes


def test_paginacion_va_debajo_de_las_filas(session: Session, settings: Settings) -> None:
    """Revisión escenario 1: las filas van antes de la paginación y del texto de página."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)
    hijos = list(widget.children)

    assert len(_filas(widget)) == 10
    lista = hijos.index(_lista(widget))
    paginacion = next(
        i
        for i, c in enumerate(hijos[lista + 1 :], lista + 1)
        if isinstance(c, widgets.HBox) and JOIN_CLASS in c._dom_classes
    )
    pagina = next(
        i
        for i, c in enumerate(hijos[lista + 1 :], lista + 1)
        if isinstance(c, widgets.HTML) and "Página 1 de 2" in c.value
    )
    assert lista < paginacion < pagina, "Orden: lista, paginación y página"
    assert not any(
        isinstance(w, widgets.Dropdown) and w.description == "Transacción"
        for w in _descendientes(widget)
    ), "RF-01: el desplegable «Transacción» queda retirado"

    _pagina(widget, "»").click()

    assert len(_filas(widget)) == 6
    assert hijos.index(_lista(widget)) == lista, "La lista conserva su lugar tras paginar"


def test_cabecera_de_lista_separada_de_los_filtros(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: margen vertical entre los filtros y la cabecera de columnas."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    hijos = list(widget.children)
    grupo = next(
        c for c in hijos if isinstance(c, widgets.VBox) and FILTER_GROUP_CLASS in c._dom_classes
    )
    lista = hijos.index(_lista(widget))
    cabecera = next(c for c in _lista(widget).children if _es_cabecera_lista(c))

    assert hijos.index(grupo) < lista, "Los filtros forman un grupo de la raíz antes de la lista"
    assert any(
        isinstance(w, widgets.Button) and w.description == "Aplicar filtros"
        for w in _descendientes(grupo)
    ), "La acción de filtros vive dentro del grupo"
    assert "cm-list-head" in cabecera._dom_classes
    margen = int(re.search(r"margin-top:\s*(\d+)px", _regla_css(".cm-list-head")).group(1))
    assert margen >= 8, "Separación vertical visible entre filtros y cabecera"


def test_celdas_de_la_lista_tienen_relleno_horizontal(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: cada celda de fila y de cabecera lleva la clase de celda y relleno lateral."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    relleno = re.search(r"padding:\s*0\s+(\d+)px", _regla_css(".cm-row .cm-cell"))
    assert relleno and int(relleno.group(1)) > 0, "Las celdas tienen relleno horizontal"
    filas = [h for h in _lista(widget).children if isinstance(h, widgets.HBox)]
    assert len(filas) == len(_filas(widget)) + 1, "Cabecera y filas tienen celdas"
    for fila in filas:
        for celda in fila.children:
            es_celda = (isinstance(celda, widgets.HTML) and 'class="cm-cell"' in celda.value) or (
                isinstance(celda, widgets.HBox) and "cm-cell" in celda._dom_classes
            )
            assert es_celda, "Cada celda de fila usa la clase cm-cell"


def test_hash_del_detalle_va_acotado_con_enlace_completo(
    session: Session, settings: Settings
) -> None:
    """Revisión escenario 3: el hash se ve abreviado, la caja no crece y el enlace lleva la URL completa."""
    ids = _datos(session)
    hash_salida = session.get(BlockchainTransaction, ids["out"]).tx_hash
    session.close()
    widget = _abrir(settings)
    _seleccionar_fila(widget, hash_salida)

    caja = next(
        c
        for c in _descendientes(_detalle(widget))
        if isinstance(c, widgets.HBox)
        and any(isinstance(x, widgets.HTML) and f"/tx/{hash_salida}" in x.value for x in c.children)
    )
    texto = next(x.value for x in caja.children if isinstance(x, widgets.HTML))

    assert caja.layout.min_width == "0" and caja.layout.max_width == "100%"
    assert f'href="https://basescan.org/tx/{hash_salida}"' in texto
    assert f">{_abrev_de(hash_salida)}</a>" in texto
    assert hash_salida not in re.sub(r'href="[^"]*"', "", texto)


def test_volumen_pagina_de_10_con_navegacion_independiente(
    session: Session, settings: Settings
) -> None:
    """El volumen se pagina igual que la lista, sin mover la página de transacciones."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Periodo").value = "day"

    def _texto_volumen() -> str:
        return " ".join(
            w.value
            for w in _descendientes_de(_desde_seccion(widget, "Volumen"))
            if isinstance(w, widgets.HTML)
        )

    assert "Página 1 de 2" in _texto_volumen()
    assert "Página 1 de 2" in _textos_de(_desde_seccion(widget, "Transacciones"))

    _pagina(widget, "Siguiente", seccion="Volumen").click()

    assert "Página 2 de 2" in _texto_volumen()
    assert "Página 1 de 2" in _textos_de(_desde_seccion(widget, "Transacciones"))


def test_filtros_de_moneda_y_red_estan_acoplados(session: Session, settings: Settings) -> None:
    """Elegir red limita las monedas a esa cadena y elegir moneda limita las redes."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    moneda = _ctl(widget, widgets.Dropdown, "Moneda")
    # Dos desplegables «Red»: primero el de sincronización, segundo el de filtro.
    red = [
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.Dropdown) and w.description == "Red"
    ][1]

    red.value = 137
    opciones_moneda = {o[1] for o in moneda.options}
    assert None in opciones_moneda and "USDC_POLYGON" in opciones_moneda
    assert "USDC_BASE" not in opciones_moneda and "ETH_BASE" not in opciones_moneda

    red.value = None
    moneda.value = "USDC_BASE"
    opciones_red = {o[1] for o in red.options}
    assert None in opciones_red and 8453 in opciones_red
    assert 137 not in opciones_red


# ----- RF-49: conciliación de tipos EUR/USD en el cuaderno de carteras ----------------------


def _sin_tipo(session: Session) -> None:
    """Una cartera propia con un cobro de USDC_BASE el 10 de marzo, sin tipo para esa fecha."""
    alfa = _wallet(session, WALLET_A, "Alfa")
    _tx(
        session,
        alfa,
        code="USDC_BASE",
        direction="incoming",
        amount="5",
        frm=EXTERNAL,
        to=WALLET_A,
        day=10,
    )
    session.commit()


@pytest.fixture(name="fuente_caida")
def _fuente_caida(monkeypatch: pytest.MonkeyPatch) -> None:
    """La fuente de tipos no responde: no hay tipo en ninguna fecha (RF-49)."""

    def falla(self: FrankfurterFxClient, *_args: object, **_kwargs: object) -> None:
        raise ExternalError("La fuente de tipos no responde")

    monkeypatch.setattr(FrankfurterFxClient, "get_rate", falla)


@pytest.fixture(name="fuente_responde")
def _fuente_responde(monkeypatch: pytest.MonkeyPatch) -> None:
    """La fuente tiene tipo para cualquier fecha pedida: no hay movimientos sin tipo."""

    def responde(
        self: FrankfurterFxClient, rate_date: date | None = None, **_kwargs: object
    ) -> dict:
        return {
            "date": rate_date,
            "base": "EUR",
            "quote": "USD",
            "rate": Decimal("1.08"),
            "source": "frankfurter",
            "provider": "ecb",
            "cached": False,
        }

    monkeypatch.setattr(FrankfurterFxClient, "get_rate", responde)


def _tabla_conciliacion(widget: widgets.Widget) -> str:
    return next(
        w.value
        for w in _descendientes(widget)
        if isinstance(w, widgets.HTML) and "<th>Activo</th>" in w.value
    )


def test_conciliacion_lista_fecha_red_activo_e_importe_y_rellena_la_fecha(
    session: Session, settings: Settings, fuente_caida: None
) -> None:
    """RF-49: la lista muestra fecha, red, activo e importe; el formulario parte de la primera."""
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)

    tabla = _tabla_conciliacion(widget)
    assert "<td>2026-03-10</td>" in tabla
    assert "<td>USDC_BASE</td>" in tabla
    assert "<td>5</td>" in tabla
    assert _ctl(widget, widgets.Text, "Fecha").value == "2026-03-10"


def test_guardar_tipo_quita_el_movimiento_de_la_lista(
    session: Session, settings: Settings, fuente_caida: None
) -> None:
    """RF-49: guardar el tipo redondea a cuatro decimales, lo registra como manual y refresca."""
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Text, "EUR/USD").value = "1,085449"

    _ctl(widget, widgets.Button, "Guardar tipo").click()

    assert "Tipo guardado para el 2026-03-10." in _textos(widget)
    assert "No hay movimientos de stablecoin sin tipo EUR/USD." in _textos(widget)
    assert _ctl(widget, widgets.Text, "EUR/USD").value == ""
    session.expire_all()
    manual = session.scalars(select(ExchangeRate).where(ExchangeRate.source == "manual")).one()
    assert manual.rate == Decimal("1.0854")
    assert manual.rate_date == date(2026, 3, 10)
    assert manual.provider is None


def test_fuente_caida_avisa_de_la_fecha_y_deja_el_movimiento_sin_tipo(
    session: Session, settings: Settings, fuente_caida: None
) -> None:
    """RF-49: si la fuente no responde, el movimiento sigue en la lista sin tipo y el aviso nombra
    la fecha; no se inventa ningún tipo."""
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)

    assert "<td>2026-03-10</td>" in _tabla_conciliacion(widget)
    assert "La fuente de tipos no respondió para 2026-03-10" in _textos(widget)


def test_fuente_que_responde_quita_el_movimiento_sin_aviso(
    session: Session, settings: Settings, fuente_responde: None
) -> None:
    """RF-49: con tipo de la fuente para su fecha, el movimiento no aparece y no hay aviso."""
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)

    assert "No hay movimientos de stablecoin sin tipo EUR/USD." in _textos(widget)
    assert "La fuente de tipos no respondió" not in _textos(widget)


@pytest.mark.parametrize(
    ("fecha", "tipo", "esperado"),
    [
        ("2026-03-10", "0", "positivo"),
        ("2026-03-10", "no es numero", "EUR/USD no es un número válido"),
        ("2026-13-01", "1.08", "fecha no válida"),
        ("", "1.08", "indique una fecha"),
    ],
)
def test_tipo_o_fecha_no_validos_muestran_error_saneado(
    session: Session, settings: Settings, fecha: str, tipo: str, esperado: str, fuente_caida: None
) -> None:
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Text, "Fecha").value = fecha
    _ctl(widget, widgets.Text, "EUR/USD").value = tipo

    _ctl(widget, widgets.Button, "Guardar tipo").click()

    assert esperado in _textos(widget)
    session.expire_all()
    assert session.scalars(select(ExchangeRate).where(ExchangeRate.source == "manual")).all() == []


def test_segundo_tipo_manual_de_la_misma_fecha_se_rechaza_en_pantalla(
    session: Session, settings: Settings, fuente_caida: None
) -> None:
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Text, "EUR/USD").value = "1.08"
    _ctl(widget, widgets.Button, "Guardar tipo").click()
    _ctl(widget, widgets.Text, "Fecha").value = "2026-03-10"
    _ctl(widget, widgets.Text, "EUR/USD").value = "1.09"

    _ctl(widget, widgets.Button, "Guardar tipo").click()

    assert "Ya hay un tipo manual para el 2026-03-10" in _textos(widget)


def test_conciliacion_sin_movimientos_muestra_estado_vacio(
    session: Session, settings: Settings
) -> None:
    _wallet(session, WALLET_A, "Alfa")
    session.commit()
    session.close()
    widget = _abrir(settings)

    assert "No hay movimientos de stablecoin sin tipo EUR/USD." in _textos(widget)
    assert _ctl(widget, widgets.Text, "Fecha").value == ""


def test_explorador_no_importa_modelos_blockchain_banking_ni_web3() -> None:
    """RF-49: el apartado usa solo el servicio de conciliación; no importa modelos ni Web3."""
    capas = _importados(UI_EXPLORADOR)

    assert not any(
        m.startswith(
            ("web3", "crypto_manager.models", "crypto_manager.blockchain", "crypto_manager.banking")
        )
        for m in capas
    )
    assert "crypto_manager.operations.fx_conciliation" in capas


# Revisión 16: «Conciliación de tipos» pasa al final del cuaderno (RF-59).


def test_conciliacion_de_tipos_cierra_el_cuaderno(
    session: Session, settings: Settings, fuente_caida: None
) -> None:
    """RF-59: el bloque de conciliación va tras «Transacciones» y su detalle, y nada lo sigue."""
    _sin_tipo(session)
    session.close()
    widget = _abrir(settings)
    hijos = list(widget.children)

    def _indice_cabecera(titulo: str) -> int:
        return next(
            i
            for i, c in enumerate(hijos)
            if isinstance(c, widgets.HTML) and f"<h4>{titulo}</h4>" in c.value
        )

    transacciones = _indice_cabecera("Transacciones")
    conciliacion = _indice_cabecera("Conciliación de tipos")
    detalle = hijos.index(_detalle(widget))

    assert transacciones < detalle < conciliacion, "la conciliación va tras el detalle"
    assert conciliacion == len(hijos) - 5, "el bloque ocupa las últimas posiciones de la raíz"
    cabecera, vista, aviso, formulario, mensaje = hijos[conciliacion:]
    assert cabecera.value == "<h4>Conciliación de tipos</h4>"
    assert "<th>Activo</th>" in vista.value, "fx_view es la tabla de movimientos sin tipo"
    assert "La fuente de tipos no respondió" in aviso.value, "fx_warning va tras la tabla"
    assert isinstance(formulario, widgets.HBox), "fecha, tipo y botón comparten fila"
    assert [getattr(c, "description", None) for c in formulario.children] == [
        "Fecha",
        "EUR/USD",
        "Guardar tipo",
    ]
    assert isinstance(mensaje, widgets.HTML) and hijos[-1] is mensaje, "fx_message cierra la raíz"


# Selección desde la fila y filtros agrupados (RF-01 a RF-05).


def test_pulsar_fila_muestra_detalle_y_resalta(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 1 (RF-01, RF-02, CB-02): la fila pulsada resalta y actualiza el detalle."""
    _datos(session)
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    objetivo = _filas(widget)[2]
    hash_objetivo = _hash_de_fila(objetivo)

    _boton_seleccion(objetivo).click()

    filas = _filas(widget)
    assert hash_objetivo in _texto_detalle(widget)
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in filas) == 1
    assert ROW_SELECTED_CLASS in filas[2]._dom_classes, "la fila elegida queda resaltada"
    assert ROW_SELECTED_CLASS not in filas[0]._dom_classes, "la anterior pierde el resaltado"
    assert _boton_seleccion(filas[2]).description == "Seleccionado"
    assert _boton_seleccion(filas[0]).description == "Seleccionar"
    assert copiados == [], "CB-02: seleccionar no copia ni abre nada"


def test_filtro_deja_fuera_la_seleccion_y_gana_la_primera_fila(
    session: Session, settings: Settings
) -> None:
    """CB-01 y RF-03: si el filtro deja fuera la fila elegida, manda la primera de la página."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _boton_seleccion(_filas(widget)[1]).click()

    _ctl(widget, widgets.Dropdown, "Moneda").value = "ETH_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    filas = _filas(widget)
    assert len(filas) == 1
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes
    assert "ETH_BASE" in _texto_detalle(widget)


def test_cambiar_de_pagina_selecciona_primera_fila(session: Session, settings: Settings) -> None:
    """Escenario 3 (RF-03): al pasar de página, el detalle muestra la primera fila de la nueva."""
    _dieciseis_transacciones(session)
    session.close()
    widget = _abrir(settings)

    _pagina(widget, "»").click()

    filas = _filas(widget)
    assert _hash_de_fila(filas[0]) in _texto_detalle(widget)
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in filas) == 1
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes


def test_filtros_agrupados_por_funcion(session: Session, settings: Settings) -> None:
    """Escenario 5 (RF-04, RF-05): cinco filas por función con la clase de campo del tema."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    grupo = next(
        c
        for c in widget.children
        if isinstance(c, widgets.VBox) and FILTER_GROUP_CLASS in c._dom_classes
    )
    filas = [c for c in grupo.children if isinstance(c, widgets.HBox)]
    esperadas: list[set[str]] = [
        {"Moneda", "Red", "Sentido"},
        {"Dirección", "Hash", "Importe"},
        {"Desde", "Hasta"},
        {"Ordenar", "Orden"},
        {"Aplicar filtros", "Limpiar"},
    ]

    assert len(filas) == len(esperadas)
    for fila, descripciones in zip(filas, esperadas, strict=True):
        assert FILTER_ROW_CLASS in fila._dom_classes, "cada grupo va en su fila alineada"
        assert {getattr(c, "description", "") for c in fila.children} == descripciones
    for fila in filas[:4]:
        for campo in fila.children:
            assert FILTER_FIELD_CLASS in campo._dom_classes, "los campos usan la clase del tema"
            assert campo.style.description_width == "110px", "etiquetas de ancho uniforme"


def test_filtros_usan_la_regla_de_campo_del_tema() -> None:
    """Escenario 7 (RF-05): la regla del tema fija altura, borde y radio comunes a los campos."""
    regla = _regla_css(".cm-filter-field input, .cm-filter-field select")
    assert re.search(r"height:\s*\d+px", regla), "altura común declarada en el tema"
    assert "border:" in regla and "border-radius:" in regla, "borde y radio comunes"
    seleccion = _regla_css(f".{ROW_SELECTED_CLASS}")
    assert "--cm-selected-bg" in seleccion, "el resaltado de fila sale del tema"


def test_volumen_muestra_periodos_mas_nuevos_primero(session: Session, settings: Settings) -> None:
    """El volumen ordena los periodos de más nuevo a más antiguo."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Periodo").value = "day"

    vista = next(
        w.value for w in _descendientes_de(_desde_seccion(widget, "Volumen")) if "<table" in w.value
    )
    fechas = re.findall(r"<tr[^>]*><td>(\d{4}-\d{2}-\d{2})</td>", vista)

    assert fechas == sorted(fechas, reverse=True)
    assert fechas[0] == "2026-03-04" and fechas[-1] == "2026-03-01"


def test_paginacion_separa_de_listas_y_centra_sus_botones(
    session: Session, settings: Settings
) -> None:
    """Los dos grupos de paginación llevan margen superior y centran el texto de cada botón."""
    _datos(session)
    session.close()
    widget = _abrir(settings)

    for seccion in ("Volumen", "Transacciones"):
        grupo = _grupo_paginacion(widget, seccion=seccion)
        margen = (grupo.layout.margin or "0").split()
        assert int(margen[0].removesuffix("px")) >= 8, f"margen superior en {seccion}"

    regla = _regla_css(".cm-join .cm-join-item")
    assert "display: inline-flex;" in regla
    assert "align-items: center;" in regla
    assert "justify-content: center;" in regla
    assert "text-align: center;" in regla
