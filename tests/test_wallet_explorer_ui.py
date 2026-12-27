"""Explorador de carteras: interacción de la UI, presentación y cuaderno.

Los widgets se prueban sin navegador: se localizan en el árbol de ``build_wallet_explorer`` y se
disparan con ``click()`` o asignando ``value``. El servicio real lee la base de pruebas; solo
se simulan la sincronización (sin RPC) y el portapapeles. Los filtros, el orden y los cálculos
están en ``test_wallet_report.py``.
"""

from __future__ import annotations

import ast
import json
import re
import webbrowser
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_blockchain_sync import EXTERNAL, WALLET_A, WALLET_B, _cfg

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.sync import wallet_sync_target
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.service import WalletService
from crypto_manager.ui import clipboard, wallet_explorer
from crypto_manager.ui.wallet_explorer import (
    build_wallet_explorer,
    render_error,
    render_transaction_detail,
    render_transactions,
    render_wallet_summary,
)

CHAIN_BASE = 8453
CHAIN_POLYGON = 137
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


def _html_con(widget: widgets.Widget, marca: str) -> str:
    """Texto del primer HTML del árbol que contiene la marca."""
    return next(
        w.value for w in _descendientes(widget) if isinstance(w, widgets.HTML) and marca in w.value
    )


def _detalle(widget: widgets.VBox) -> widgets.VBox:
    """Bloque de detalle: el último hijo de la raíz, con su confirmación de copia."""
    return widget.children[-1]


def _lista(widget: widgets.VBox) -> widgets.VBox:
    """Caja de filas de la lista: el hijo de la raíz justo antes del selector de transacción."""
    hijos = list(widget.children)
    indice = next(
        i
        for i, c in enumerate(hijos)
        if isinstance(c, widgets.Dropdown) and c.description == "Transacción"
    )
    return hijos[indice - 1]


def _filas(widget: widgets.VBox) -> list[widgets.HBox]:
    """Filas de datos de la lista; la cabecera es un HTML, no cuenta."""
    return [h for h in _lista(widget).children if isinstance(h, widgets.HBox)]


def _pagina(widget: widgets.VBox, nombre: str) -> widgets.Button:
    """Botón de paginación: «« » o «»» por su texto, «Anterior» o «Siguiente» por su tooltip."""
    return next(
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.Button) and nombre in (w.description, w.tooltip)
    )


def _grupo_paginacion(widget: widgets.VBox) -> widgets.HBox:
    """Grupo unido de paginación: la caja con la clase de grupo del tema."""
    return next(
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.HBox) and "cm-join" in w._dom_classes
    )


def _boton_fila(fila: widgets.HBox, descripcion: str) -> widgets.Button:
    return next(
        c for c in fila.children if isinstance(c, widgets.Button) and c.description == descripcion
    )


def _texto_fila(fila: widgets.HBox) -> str:
    return " ".join(w.value for w in _descendientes(fila) if isinstance(w, widgets.HTML))


def _texto_lista(widget: widgets.VBox) -> str:
    """Texto HTML de toda la lista, cabecera incluida."""
    return " ".join(w.value for w in _descendientes(_lista(widget)) if isinstance(w, widgets.HTML))


def _cabecera_lista(widget: widgets.VBox) -> str:
    return next(
        c.value
        for c in _lista(widget).children
        if isinstance(c, widgets.HTML) and "cm-row-head" in c.value
    )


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

    def _sync(self: WalletService, wallet_id: int, chain_id: int | None = None) -> list[Any]:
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

    def _sync(self: WalletService, wallet_id: int, chain_id: int | None = None) -> list[Any]:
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

    _ctl(widget, widgets.Dropdown, "Transacción").value = ids["out"]

    detalle = _html_con(widget, "Detalle de la transacción")
    assert ids["out_hash"] in detalle
    assert WALLET_A in detalle and WALLET_B in detalle
    assert "2026-03-02 13:00" in detalle
    assert "USDC_BASE" in detalle
    assert "enviada" in detalle
    assert "interna entre carteras propias" in detalle
    assert "2 USD" in detalle


def test_detalle_sin_valor_para_moneda_no_aceptada(session: Session, settings: Settings) -> None:
    """RF-03: una moneda sin tasa muestra «sin valor» y ningún importe USD."""
    ids = _datos(session)
    session.close()
    widget = _abrir(settings)

    _ctl(widget, widgets.Dropdown, "Transacción").value = ids["eth"]

    detalle = _html_con(widget, "Detalle de la transacción")
    assert "sin valor" in detalle
    assert " USD" not in detalle.replace("Valor en USD", "")


def test_lista_muestra_direcciones_abreviadas_y_filtra_por_moneda(
    session: Session, settings: Settings
) -> None:
    """RNF-04 y RF-05: la lista abrevia direcciones y el filtro deja solo la moneda elegida."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 4

    _ctl(widget, widgets.Dropdown, "Moneda").value = "USDC_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 2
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
    antes = len(_ctl(widget, widgets.Dropdown, "Transacción").options)

    _ctl(widget, widgets.Text, "Desde").value = "2026-13-01"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()

    assert "Desde: fecha no válida" in _html_con(widget, "fecha no válida")
    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == antes


def test_limpiar_restaura_la_lista_completa(session: Session, settings: Settings) -> None:
    """Los filtros se limpian y la lista vuelve a mostrar todas las transacciones."""
    _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Moneda").value = "ETH_BASE"
    _ctl(widget, widgets.Button, "Aplicar filtros").click()
    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 1

    _ctl(widget, widgets.Button, "Limpiar").click()

    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 4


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
    detalle = render_transaction_detail(servicio.wallet_transactions(a.id)[0])

    assert "<script>x</script>" not in resumen
    assert "&lt;script&gt;x&lt;/script&gt;" in resumen
    assert "<b>x</b>" not in lista and "&lt;b&gt;x&lt;/b&gt;" in lista
    assert "<b>x</b>" not in detalle and "&lt;b&gt;x&lt;/b&gt;" in detalle


def test_actividad_y_sincronizacion_en_cabecera(session: Session, settings: Settings) -> None:
    """Escenario 9: primera y última actividad, y estado por red o «no ejecutada»."""
    a = _datos(session)["a"]
    session.add(
        SyncHistory(
            source_type="blockchain",
            target=wallet_sync_target(a, CHAIN_BASE),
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
    assert "Valor total en USD: 8 USD" in texto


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

    assert widget.children[0].value.startswith("<style>")


# Revisión 1 de la PR #13: copia directa en la lista, paginación, detalle separado y scanner.


def _botones_fuera_del_detalle(widget: widgets.VBox) -> list[widgets.Button]:
    """Botones del explorador que no están dentro del bloque de detalle (último hijo)."""
    detalle = widget.children[-1]
    dentro = {id(w) for w in _descendientes(detalle)}
    return [
        w for w in _descendientes(widget) if isinstance(w, widgets.Button) and id(w) not in dentro
    ]


def test_cada_direccion_y_hash_de_la_lista_tiene_copia_directa(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión escenario 1: la lista copia contrapartes y hashes sin seleccionar la fila."""
    ids = _datos(session)
    esperados: set[str] = set()
    for tx in session.scalars(
        select(BlockchainTransaction).where(BlockchainTransaction.wallet_id == ids["a"])
    ):
        esperados.add(tx.tx_hash)
        esperados.add(tx.to_address if tx.direction == "outgoing" else tx.from_address)
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)

    for boton in _botones_fuera_del_detalle(widget):
        if str(boton.description).startswith("Copiar"):
            boton.click()

    faltan = esperados - set(copiados)
    assert not faltan, f"Valores de la lista sin copia directa: {len(faltan)}"


def test_detalle_copia_hash_origen_y_destino(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 1: en el detalle, cada botón copia el valor completo de la transacción."""
    ids = _datos(session)
    hash_salida = session.get(BlockchainTransaction, ids["out"]).tx_hash
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Transacción").value = ids["out"]

    _ctl(_detalle(widget), widgets.Button, "Copiar hash").click()
    _ctl(_detalle(widget), widgets.Button, "Copiar origen").click()
    _ctl(_detalle(widget), widgets.Button, "Copiar destino").click()

    assert copiados == [hash_salida, WALLET_A, WALLET_B]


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
    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 10
    assert "Página 1 de 2" in _textos(widget)

    _pagina(widget, "»").click()

    assert len(_filas(widget)) == 6
    assert "Página 2 de 2" in _textos(widget)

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
        "Solo la sincronización consulta la red",
    ):
        assert retirado not in todo


def test_todas_las_copias_son_enlaces_sin_boton(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión escenario 2: cada acción de copiar es un enlace subrayado y copia el valor completo."""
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

    acciones = [
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.Button) and str(w.description).startswith("Copiar")
    ]
    assert acciones, "Hay acciones de copiar"
    for accion in acciones:
        assert "cm-address-link" in accion._dom_classes, f"{accion.description} no es un enlace"
        assert accion.style.button_color is None, "El enlace no lleva estilo de botón"
    assert not any(
        isinstance(w, widgets.Button)
        and w.description.startswith("Copiar")
        and "cm-address-link" not in w._dom_classes
        for w in _descendientes(widget)
    )

    for accion in acciones:
        if not accion.disabled:
            accion.click()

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

    assert cabeceras == ["Fecha", "Red", "Moneda", "Importe", "Valor USD", "Contraparte", "Hash"]
    assert "Tipo" not in cabeceras and "Sentido" not in cabeceras


def test_detalle_queda_en_bloque_separado_de_la_lista(session: Session, settings: Settings) -> None:
    """Revisión escenario 2: el detalle es un bloque propio, con espacio y tarjeta con borde."""
    ids = _datos(session)
    session.close()
    widget = _abrir(settings)
    _ctl(widget, widgets.Dropdown, "Transacción").value = ids["out"]

    bloque = widget.children[-1]
    espacio = str(bloque.layout.margin or "0").split()[0]

    assert isinstance(bloque, widgets.VBox)
    assert espacio not in ("0", "0px"), "El detalle debe separarse de la lista"
    textos_bloque = [w.value for w in _descendientes(bloque) if isinstance(w, widgets.HTML)]
    assert any('class="cm-card"' in t and "Detalle de la transacción" in t for t in textos_bloque)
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

    _ctl(widget, widgets.Dropdown, "Transacción").value = ids["poly"]

    detalle = _html_con(widget, "Detalle de la transacción")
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
        "usd_value": None,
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


def test_copia_por_fila_copia_valor_completo_y_confirma_abreviado(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revisión escenario 1: cada fila copia su contraparte y su hash completos, sin seleccionarla."""
    ids = _datos(session)
    esperados: set[str] = set()
    for tx in session.scalars(
        select(BlockchainTransaction).where(BlockchainTransaction.wallet_id == ids["a"])
    ):
        esperados.add(tx.tx_hash)
        esperados.add(tx.to_address if tx.direction == "outgoing" else tx.from_address)
    session.close()
    copiados: list[str] = []
    monkeypatch.setattr(wallet_explorer, "copy_text", copiados.append)
    widget = _abrir(settings)
    fila = _filas(widget)[0]
    primera = _ctl(widget, widgets.Dropdown, "Transacción").options[0][1]
    contraparte = _contraparte_completa(session, primera)

    _boton_fila(fila, "Copiar contraparte").click()

    assert copiados == [contraparte]
    confirmacion = _html_con(_detalle(widget), "Copiado (contraparte)")
    assert _abrev_de(contraparte) in confirmacion
    assert contraparte not in confirmacion

    copiados.clear()
    for fila in _filas(widget):
        _boton_fila(fila, "Copiar contraparte").click()
        _boton_fila(fila, "Copiar hash").click()

    assert set(copiados) == esperados
    assert len(copiados) == 2 * len(_filas(widget))


def test_contraparte_vacia_no_ofrece_copia(session: Session, settings: Settings) -> None:
    """CB-02: una fila sin contraparte muestra «sin dirección» y su botón está desactivado."""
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

    assert "sin dirección" in _texto_fila(fila)
    assert _boton_fila(fila, "Copiar contraparte").disabled is True
    assert _boton_fila(fila, "Copiar hash").disabled is False


def test_detalle_inicial_muestra_primera_transaccion(session: Session, settings: Settings) -> None:
    """RF-04: al cargar, el detalle es la primera transacción de la lista sin seleccionar nada."""
    _datos(session)
    session.close()

    widget = _abrir(settings)

    selector = _ctl(widget, widgets.Dropdown, "Transacción")
    assert selector.value == selector.options[0][1]
    hash_primera = session.get(BlockchainTransaction, selector.value).tx_hash
    detalle = _html_con(_detalle(widget), "Detalle de la transacción")
    assert hash_primera in detalle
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
    assert len(_ctl(widget, widgets.Dropdown, "Transacción").options) == 0
    assert "Sin transacción" in _html_con(_detalle(widget), "Sin transacción")
    assert not any(
        isinstance(w, widgets.Button) and w.tooltip == "Siguiente" for w in _descendientes(widget)
    )
    assert not any(
        isinstance(w, widgets.Button) and w.tooltip == "Anterior" for w in _descendientes(widget)
    )
