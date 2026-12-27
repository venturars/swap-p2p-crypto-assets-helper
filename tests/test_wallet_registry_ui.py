"""Cuaderno de registro de carteras: composición, presentación, acciones y fronteras de capas.

Las acciones se prueban con los widgets reales de ipywidgets sobre la base SQLite temporal y
sin RPC. Las funciones de render son puras y no necesitan Jupyter.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import ipywidgets as widgets
import pytest
from catalog_seed import seed_catalog
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.config.settings import Settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.models import AuditLog, Wallet
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import WalletCreate
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui import clipboard, theme, wallet_registry
from crypto_manager.ui.wallet_registry import (
    build_wallet_registry,
    render_error,
    render_result,
    render_wallet_table,
    show_wallet_registry,
)

ROOT = Path(__file__).resolve().parents[1]
CUADERNO = ROOT / "src/crypto_manager/ui/wallet_registry.ipynb"
BASE = 8453
WALLET_A = "0x1111111111111111111111111111111111111111"
CONTRACT_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
PROHIBIDOS = ("crypto_manager.models", "crypto_manager.blockchain", "crypto_manager.banking")


def _walk(widget: Any) -> Iterator[Any]:
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _por_descripcion(box: widgets.VBox, texto: str) -> Any:
    return next(w for w in _walk(box) if getattr(w, "description", None) == texto)


def _boton(box: widgets.VBox, texto: str) -> widgets.Button:
    return next(w for w in _walk(box) if isinstance(w, widgets.Button) and w.description == texto)


def _salida(box: widgets.VBox) -> str:
    return str(box.children[-1].value)


def _imports_de(fuente: str) -> list[str]:
    arbol = ast.parse(fuente)
    modulos: list[str] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            modulos.extend(alias.name for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            modulos.append(nodo.module)
    return modulos


def _engine(settings: Settings) -> Any:
    return create_engine(settings.database_url)


@pytest.fixture(autouse=True)
def _catalogo_sembrado(settings: Settings) -> None:
    """Cada prueba del cuaderno arranca con el catálogo sembrado, como la base real."""
    _base_con_catalogo(settings).dispose()


def _base_con_catalogo(settings: Settings) -> Any:
    """Base lista para el cuaderno: ``ensure_schema`` no siembra, así que se siembra el catálogo."""
    engine = ensure_schema(settings.database_url)
    with Session(engine) as seed:
        seed_catalog(seed)
        seed.commit()
    return engine


def _cartera_en_base(settings: Settings, direccion: str = WALLET_A, alias: str = "Base") -> int:
    """Da de alta una cartera directamente con el servicio, para preparar el cuaderno."""
    engine = _base_con_catalogo(settings)
    with Session(engine) as session:
        creada = WalletRegistryService(session).register_wallet(
            WalletCreate(
                alias=alias,
                address=direccion,
                chain_ids=[BASE],
                tokens=[{"chain_id": BASE, "contract_address": CONTRACT_BASE}],
            )
        )
        session.commit()
    engine.dispose()
    return int(creada["id"])


# --- Composición y fronteras --------------------------------------------


def test_cuaderno_solo_importa_y_llama_a_show_wallet_registry() -> None:
    """El cuaderno solo importa ``show_wallet_registry`` y lo llama una vez."""
    cuaderno = json.loads(CUADERNO.read_text(encoding="utf-8"))
    codigo = [
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "code"
    ]
    fuentes = [f for f in codigo if f.strip()]

    assert len(fuentes) == 1
    arbol = ast.parse(fuentes[0])
    importaciones = [n for n in arbol.body if isinstance(n, ast.ImportFrom)]
    assert [(n.module, [a.name for a in n.names]) for n in importaciones] == [
        ("crypto_manager.ui", ["show_wallet_registry"])
    ]
    llamadas = [
        n.func.id
        for n in ast.walk(arbol)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    ]
    assert llamadas == ["show_wallet_registry"]


def test_presentacion_no_importa_modelos_blockchain_banking_ni_web3() -> None:
    """La parte de presentación no importa el núcleo ni Web3."""
    modulos = _imports_de(Path(wallet_registry.__file__).read_text(encoding="utf-8"))

    for modulo in modulos:
        assert not modulo.startswith(PROHIBIDOS), f"importa {modulo}"
        assert modulo.split(".")[0] != "web3", "importa web3"


def test_contratos_de_import_linter_se_cumplen() -> None:
    """``lint-imports`` mantiene sus contratos en verde."""
    ejecutable = Path(sys.executable).parent / "lint-imports"
    resultado = subprocess.run(
        [str(ejecutable)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "0 broken" in resultado.stdout


# --- Presentación pura ---------------------------------------------------------------


def test_render_wallet_table_escapa_y_abrevia() -> None:
    """Los valores de la base se escapan y la dirección sale abreviada, no completa."""
    tabla = render_wallet_table(
        [
            {
                "id": 1,
                "alias": "<img src=x>",
                "display_address": "0x1111111111111111111111111111111111111111",
                "networks": [{"chain_id": BASE, "name": "base"}],
                "tokens": [{"asset_code": "USDC_BASE"}],
            }
        ]
    )

    assert "<img" not in tabla
    assert "&lt;img src=x&gt;" in tabla
    assert "0x1111…1111" in tabla
    assert "0x1111111111111111111111111111111111111111" not in tabla
    assert "USDC_BASE" in tabla


def test_render_wallet_table_sin_carteras_muestra_aviso() -> None:
    """Sin carteras activas la tabla es un aviso, no un error."""
    assert "No hay carteras activas" in render_wallet_table([])


def test_render_result_escapa_el_mensaje() -> None:
    """El mensaje de resultado se escapa antes de pintarlo."""
    texto = render_result("<b>hola</b>", ok=True)

    assert "<b>hola</b>" not in texto
    assert "&lt;b&gt;hola&lt;/b&gt;" in texto


def test_render_error_abrevia_la_direccion_y_sanea() -> None:
    """El error muestra la dirección abreviada (6 y 4 caracteres) y sin secretos."""
    texto = render_error(
        DomainError(f"La dirección {WALLET_A} ya está registrada en token=clave-123")
    )

    assert "0x1111…1111" in texto
    assert WALLET_A not in texto
    assert "clave-123" not in texto


def test_render_error_no_filtra_parametros_de_sqlalchemy() -> None:
    """RNF-17: una excepción de SQLAlchemy no muestra sus parámetros ni el valor de la fila."""
    from sqlalchemy.exc import OperationalError

    valor = "Ref-cartera-55-secreta"
    texto = render_error(
        OperationalError(
            "INSERT INTO wallets (alias) VALUES (?)",
            {"p1": valor},
            Exception("disk I/O error"),
        )
    )

    assert "cm-banner-error" in texto
    assert "No se pudo completar la acción. Revisa los datos y vuelve a intentarlo." in texto
    assert valor not in texto
    assert "[parameters" not in texto
    assert "disk I/O error" not in texto


# --- Construcción y acciones con widgets reales -----------------------------------------------


def test_show_wallet_registry_devuelve_el_cuaderno(settings: Settings) -> None:
    """``show_wallet_registry`` devuelve un contenedor con el formulario y las acciones."""
    cuaderno = show_wallet_registry(settings)

    assert isinstance(cuaderno, widgets.VBox)
    selector = _por_descripcion(cuaderno, "Cartera")
    assert selector.options[0][0] == "Nueva cartera"
    assert _boton(cuaderno, "Guardar")
    assert _boton(cuaderno, "Dar de baja")
    assert _salida(cuaderno) == ""


def test_alta_desde_el_cuaderno_guarda_la_cartera_sin_rpc(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El alta desde el cuaderno guarda la cartera y no abre el RPC."""

    class RpcProhibido:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("El cuaderno no puede abrir el RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", RpcProhibido)
    cuaderno = build_wallet_registry(settings)

    _por_descripcion(cuaderno, "Alias").value = "Desde el cuaderno"
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A
    _alternancia_red(cuaderno, "base").value = True
    _alternancia_token(cuaderno, "USDC_BASE").value = True
    _boton(cuaderno, "Guardar").click()

    assert "dada de alta" in _salida(cuaderno)
    with Session(_engine(settings)) as session:
        fila = session.scalars(select(Wallet)).one()
        assert fila.alias == "Desde el cuaderno"
        assert fila.address == WALLET_A
        (alta,) = session.scalars(select(AuditLog).where(AuditLog.action == "create")).all()
        assert alta.entity_type == "wallet"


def test_edicion_desde_el_cuaderno_cambia_el_alias(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Editar en el cuaderno cambia datos locales y no llama al RPC."""

    class RpcProhibido:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("La edición no puede abrir el RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", RpcProhibido)
    cartera_id = _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Cartera").value = cartera_id

    _por_descripcion(cuaderno, "Alias").value = "Renombrada"
    _boton(cuaderno, "Guardar").click()

    assert "actualizada" in _salida(cuaderno)
    with Session(_engine(settings)) as session:
        assert session.get(Wallet, cartera_id).alias == "Renombrada"  # type: ignore[union-attr]
        assert len(session.scalars(select(AuditLog).where(AuditLog.action == "update")).all()) == 1


def test_baja_pide_segundo_clic_y_luego_confirma(settings: Settings) -> None:
    """«Dar de baja» solo muestra la confirmación; el segundo clic da de baja."""
    cartera_id = _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Cartera").value = cartera_id
    confirmar = _boton(cuaderno, "Confirmar baja")
    assert confirmar.layout.display == "none"

    _boton(cuaderno, "Dar de baja").click()

    assert confirmar.layout.display == ""
    with Session(_engine(settings)) as session:
        assert session.get(Wallet, cartera_id).is_active is True  # type: ignore[union-attr]

    confirmar.click()

    assert "dada de baja" in _salida(cuaderno)
    assert confirmar.layout.display == "none"
    with Session(_engine(settings)) as session:
        fila = session.get(Wallet, cartera_id)
        assert fila is not None and fila.is_active is False


def test_error_del_cuaderno_muestra_la_direccion_abreviada(settings: Settings) -> None:
    """Una dirección duplicada se rechaza en el cuaderno con la forma abreviada."""
    _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Cartera").value = "nueva"
    _por_descripcion(cuaderno, "Alias").value = "Repetida"
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A
    _alternancia_red(cuaderno, "base").value = True
    _boton(cuaderno, "Guardar").click()

    salida = _salida(cuaderno)
    assert "Error" in salida
    assert "0x1111…1111" in salida
    assert WALLET_A not in salida
    with Session(_engine(settings)) as session:
        assert len(session.scalars(select(Wallet)).all()) == 1


def test_ui_exporta_show_wallet_registry() -> None:
    """La raíz de composición exporta ``show_wallet_registry`` desde ``crypto_manager.ui``."""
    from crypto_manager import ui

    assert ui.show_wallet_registry is show_wallet_registry


def test_sin_carteras_el_selector_solo_ofrece_alta(settings: Settings) -> None:
    """Sin carteras, el selector muestra solo «Nueva cartera» y el formulario queda vacío."""
    cuaderno = build_wallet_registry(settings)

    selector = _por_descripcion(cuaderno, "Cartera")
    assert [valor for _, valor in selector.options] == ["nueva"]
    assert _por_descripcion(cuaderno, "Alias").value == ""
    assert _por_descripcion(cuaderno, "Dirección").disabled is False


def test_alta_sin_redes_muestra_error_y_no_crea_cartera(settings: Settings) -> None:
    """El cuaderno delega la validación en el servicio: sin redes, la alta se rechaza allí."""
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Alias").value = "Sin redes"
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A
    _boton(cuaderno, "Guardar").click()

    assert "Error" in _salida(cuaderno)
    with Session(_engine(settings)) as session:
        assert session.scalars(select(Wallet)).all() == []


def test_los_widgets_son_del_tipo_esperado(settings: Settings) -> None:
    """Dropdown de cartera, Text de alias y dirección, y botones de alternancia de redes y tokens."""
    cuaderno = build_wallet_registry(settings)

    assert isinstance(_por_descripcion(cuaderno, "Cartera"), widgets.Dropdown)
    assert isinstance(_por_descripcion(cuaderno, "Alias"), widgets.Text)
    assert isinstance(_por_descripcion(cuaderno, "Dirección"), widgets.Text)
    assert isinstance(_alternancia_red(cuaderno, "base"), widgets.ToggleButton)
    assert isinstance(_fila_con_etiqueta(cuaderno, "Redes").children[0], widgets.HTML)
    assert isinstance(_fila_con_etiqueta(cuaderno, "Tokens").children[0], widgets.HTML)
    assert not any(isinstance(w, widgets.SelectMultiple) for w in _walk(cuaderno))


# --- Presentación con el tema visual ------------------------------


def _cartera_con_nombres_largos(settings: Settings) -> int:
    """Cartera con alias y redes del catálogo, para comprobar el ancho y los distintivos."""
    alias = "Cartera con un nombre bastante largo para la tabla y el selector"
    engine = _base_con_catalogo(settings)
    with Session(engine) as session:
        creada = WalletRegistryService(session).register_wallet(
            WalletCreate(
                alias=alias,
                address=WALLET_A,
                chain_ids=[BASE],
                tokens=[{"chain_id": BASE, "contract_address": CONTRACT_BASE}],
            )
        )
        session.commit()
    engine.dispose()
    return int(creada["id"])


def test_presentacion_en_bloques_con_estilo_y_tabla(settings: Settings) -> None:
    """El primer hijo lleva el estilo, aparecen los dos bloques y la tabla es cm-table."""
    _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)

    assert isinstance(cuaderno.children[0], widgets.HTML)
    assert cuaderno.children[0].value.startswith("<style>")
    textos = " ".join(w.value for w in _walk(cuaderno) if isinstance(w, widgets.HTML))
    assert "Carteras registradas" in textos
    assert "Datos de la cartera" in textos
    cabecera = _bloque_tabla(cuaderno).children[1]
    assert "cm-table" in cabecera._dom_classes
    assert "cm-row-head" in cabecera._dom_classes


def test_campos_a_ancho_completo_y_sin_recortes(settings: Settings) -> None:
    """Selector, alias, dirección, redes y tokens ocupan el 100 % y el CSS no recorta."""
    _cartera_con_nombres_largos(settings)
    cuaderno = build_wallet_registry(settings)

    for descripcion in ("Cartera", "Alias", "Dirección"):
        campo = _por_descripcion(cuaderno, descripcion)
        assert campo.layout.width == "calc(100% - 32px)", descripcion
        assert campo.layout.max_width == "calc(100% - 32px)", descripcion
    for etiqueta in ("Redes", "Tokens"):
        assert _fila_con_etiqueta(cuaderno, etiqueta).children[0].layout.width == "110px"
    assert "text-overflow" not in theme.CSS
    assert "ellipsis" not in theme.CSS


def test_direccion_monoespaciada_en_tabla_y_campo(settings: Settings) -> None:
    """La dirección abreviada va en un span cm-mono y el campo lleva la misma clase."""
    _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)

    enlace = _copiar_de_fila(cuaderno, "Base")
    assert "cm-address-link" in enlace._dom_classes
    assert enlace.description == "0x1111…1111"
    assert '<span class="cm-mono">' not in _tabla(cuaderno)
    assert WALLET_A not in _tabla(cuaderno)
    assert "cm-mono" in _por_descripcion(cuaderno, "Dirección")._dom_classes
    assert "cm-badge" in _tabla(cuaderno)
    assert "cm-badge-token" in _tabla(cuaderno)
    assert "USDC_BASE" in _tabla(cuaderno)


def test_avisos_por_tipo_conservan_el_texto(settings: Settings) -> None:
    """Éxito en verde, error en rojo y baja pendiente en ámbar, con el mismo texto."""
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Alias").value = "Alta con aviso"
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A
    _alternancia_red(cuaderno, "base").value = True
    _boton(cuaderno, "Guardar").click()
    assert "cm-banner-ok" in _salida(cuaderno)
    assert "dada de alta" in _salida(cuaderno)

    _por_descripcion(cuaderno, "Cartera").value = "nueva"
    _por_descripcion(cuaderno, "Alias").value = "Repetida"
    _boton(cuaderno, "Guardar").click()
    assert "cm-banner-error" in _salida(cuaderno)
    assert "Error" in _salida(cuaderno)

    _por_descripcion(cuaderno, "Cartera").value = _por_descripcion(cuaderno, "Cartera").options[1][
        1
    ]
    _boton(cuaderno, "Dar de baja").click()
    assert "cm-banner-warning" in _salida(cuaderno)
    assert "Pulse «Confirmar baja» para dar de baja la cartera." in _salida(cuaderno)


def test_sin_carteras_la_tabla_muestra_el_estado_vacio(settings: Settings) -> None:
    """Sin carteras, la tabla es un estado vacío con el mismo aviso de texto de hoy."""
    cuaderno = build_wallet_registry(settings)

    tabla = _tabla(cuaderno)
    assert 'class="cm-empty"' in tabla
    assert "No hay carteras activas registradas." in tabla
    assert "<table" not in tabla


def _bloque_tabla(cuaderno: widgets.VBox) -> widgets.VBox:
    """Bloque «Carteras registradas»: el VBox cuyo primer hijo es su título."""
    return next(
        w
        for w in _walk(cuaderno)
        if isinstance(w, widgets.VBox)
        and w.children
        and isinstance(w.children[0], widgets.HTML)
        and "Carteras registradas" in str(w.children[0].value)
    )


def _tabla(cuaderno: widgets.VBox) -> str:
    """HTML visible del bloque «Carteras registradas», con título, filas y estado vacío."""
    return " ".join(
        str(w.value) for w in _walk(_bloque_tabla(cuaderno)) if isinstance(w, widgets.HTML)
    )


def _filas_de_cartera(cuaderno: widgets.VBox) -> list[widgets.HBox]:
    """Filas de cartera de la tabla, sin la cabecera."""
    return [
        w
        for w in _bloque_tabla(cuaderno).children
        if isinstance(w, widgets.HBox)
        and "cm-row" in w._dom_classes
        and "cm-row-head" not in w._dom_classes
    ]


def _copiar_de_fila(cuaderno: widgets.VBox, alias: str) -> widgets.Button:
    """Enlace de dirección de la fila cuyo alias se indica; es el botón que copia."""
    fila = next(f for f in _filas_de_cartera(cuaderno) if alias in _tabla_de_fila(f))
    return next(w for w in _walk(fila) if isinstance(w, widgets.Button))


def _tabla_de_fila(fila: widgets.HBox) -> str:
    return " ".join(str(w.value) for w in _walk(fila) if isinstance(w, widgets.HTML))


def _alternancia_red(cuaderno: widgets.VBox, nombre: str) -> widgets.ToggleButton:
    """Botón de alternancia de una red, por su nombre del catálogo."""
    return next(
        w
        for w in _walk(cuaderno)
        if isinstance(w, widgets.ToggleButton) and w.description == nombre
    )


def _alternancia_token(cuaderno: widgets.VBox, asset: str) -> widgets.ToggleButton:
    """Botón de alternancia de un token, por su código de activo (``USDC_BASE``)."""
    return next(
        w
        for w in _walk(cuaderno)
        if isinstance(w, widgets.ToggleButton) and str(w.description).startswith(asset)
    )


def _fila_con_etiqueta(cuaderno: widgets.VBox, texto: str) -> widgets.HBox:
    """Fila del formulario cuya etiqueta HTML es ``texto`` («Redes» o «Tokens»)."""
    return next(
        w
        for w in _walk(cuaderno)
        if isinstance(w, widgets.HBox)
        and w.children
        and isinstance(w.children[0], widgets.HTML)
        and w.children[0].value == texto
    )


def _tokens_visibles(cuaderno: widgets.VBox) -> list[widgets.ToggleButton]:
    """Botones de token que la fila «Tokens» muestra ahora."""
    return list(_fila_con_etiqueta(cuaderno, "Tokens").children[1].children)


# --- Traducción visual y copia de dirección ---------------------------------------------------


def test_formulario_sin_desbordamiento_y_etiquetas_alineadas(settings: Settings) -> None:
    """El formulario ocupa todo el ancho sin padding y los campos comparten ancho de etiqueta."""
    _cartera_con_nombres_largos(settings)
    cuaderno = build_wallet_registry(settings)
    form = cuaderno.children[3]

    assert isinstance(form, widgets.VBox)
    assert form.layout.width == "100%"
    assert form.layout.padding == "0"
    assert "cm-card" in form._dom_classes
    for descripcion in ("Cartera", "Alias", "Dirección"):
        campo = _por_descripcion(cuaderno, descripcion)
        assert campo.style.description_width == "110px", descripcion
        assert campo.layout.width == "calc(100% - 32px)", descripcion
    tarjeta = theme.CSS.split(".cm-card {", 1)[1].split("}", 1)[0]
    assert "box-sizing: border-box;" in tarjeta
    assert "max-width: 100%;" in tarjeta


def test_boton_de_baja_con_estilo_propio(settings: Settings) -> None:
    """«Dar de baja» se distingue de «Guardar» y «Confirmar baja»."""
    _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)
    guardar = _boton(cuaderno, "Guardar")
    baja = _boton(cuaderno, "Dar de baja")
    confirmar = _boton(cuaderno, "Confirmar baja")
    copiar = _boton(cuaderno, "Copiar dirección")

    assert baja.style.button_color == theme.PALETTE["deactivate_bg"] == "#fff1f0"
    assert theme.BUTTON_CLASS_DEACTIVATE in baja._dom_classes
    assert "color: var(--cm-error);" in theme.CSS
    assert theme.PALETTE["error"] == "#b42318"
    assert guardar.style.button_color == theme.PALETTE["primary_bg"] == "#ddf4ff"
    assert guardar.style.text_color == theme.PALETTE["primary_text"] == "#0969da"
    assert guardar.style.font_weight == "600"
    assert confirmar.style.button_color == theme.PALETTE["error"]
    assert confirmar.style.text_color == "#ffffff"
    assert confirmar.style.font_weight == "600"
    assert confirmar.layout.display == "none"
    for boton in (guardar, baja, confirmar, copiar):
        assert boton.layout.min_width == "140px"
        assert boton.layout.margin == "0 12px 8px 0"


def test_fila_de_acciones_alineada_con_los_tres_botones(settings: Settings) -> None:
    """«Guardar», «Dar de baja» y «Confirmar baja» comparten fila con ``ACTION_LAYOUT``."""
    cuaderno = build_wallet_registry(settings)
    fila = next(
        w
        for w in _walk(cuaderno)
        if isinstance(w, widgets.HBox) and _boton(cuaderno, "Guardar") in w.children
    )

    assert list(fila.children) == [
        _boton(cuaderno, "Guardar"),
        _boton(cuaderno, "Dar de baja"),
        _boton(cuaderno, "Confirmar baja"),
    ]
    assert fila.layout.flex_flow == "row wrap"
    assert fila.layout.justify_content == "flex-start"
    assert fila.layout.padding == "8px 0 0 0"


def test_copiar_bajo_los_campos_en_fila_propia(settings: Settings) -> None:
    """«Copiar dirección» va en su propia fila, sin «Dirección», después de «Tokens» y antes de las acciones."""
    _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)
    formulario = cuaderno.children[3]
    copiar = _boton(cuaderno, "Copiar dirección")
    fila = next(
        w
        for w in formulario.children
        if isinstance(w, widgets.HBox) and any(hijo is copiar for hijo in w.children)
    )
    posicion = list(formulario.children).index

    assert not any(hijo is _por_descripcion(cuaderno, "Dirección") for hijo in fila.children)
    assert posicion(fila) == posicion(_fila_con_etiqueta(cuaderno, "Tokens")) + 1
    assert posicion(fila) + 1 == len(formulario.children) - 1
    assert "Copiar dirección" not in _tabla(cuaderno)
    assert WALLET_A not in _tabla(cuaderno)


def test_copia_por_fila_copia_la_direccion_completa_sin_exponerla(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El enlace de la fila copia la dirección completa y no la deja en el HTML."""
    copiados: list[str] = []
    monkeypatch.setattr(wallet_registry, "_copy_text", copiados.append)
    _cartera_en_base(settings, alias="Fila")
    cuaderno = build_wallet_registry(settings)

    _copiar_de_fila(cuaderno, "Fila").click()

    assert copiados == [WALLET_A]
    salida = _salida(cuaderno)
    assert "cm-banner-ok" in salida
    assert "Dirección copiada." in salida
    assert WALLET_A not in salida
    assert WALLET_A not in _tabla(cuaderno)
    assert _copiar_de_fila(cuaderno, "Fila").description == "Copiado ✓"


def test_copia_por_fila_con_error_muestra_aviso_saneado(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fallo en la copia de fila se sanea con ``render_error``."""

    def falla(_texto: str) -> None:
        raise RuntimeError(f"No se pudo copiar {WALLET_A} con token=secreto-456")

    monkeypatch.setattr(wallet_registry, "_copy_text", falla)
    _cartera_en_base(settings, alias="Fila")
    cuaderno = build_wallet_registry(settings)

    _copiar_de_fila(cuaderno, "Fila").click()

    salida = _salida(cuaderno)
    # RNF-17: una excepción que no es de dominio muestra el mensaje genérico, sin su texto.
    assert "cm-banner-error" in salida
    assert "No se pudo completar la acción" in salida
    assert WALLET_A not in salida
    assert "secreto-456" not in salida


def test_cada_fila_copia_su_propia_direccion_tras_el_alta(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tras dar de alta, la tabla se reconstruye y cada enlace apunta a su dirección."""
    copiados: list[str] = []
    monkeypatch.setattr(wallet_registry, "_copy_text", copiados.append)
    otra = "0x2222222222222222222222222222222222222222"
    _cartera_en_base(settings, alias="Primera")
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Cartera").value = "nueva"
    _por_descripcion(cuaderno, "Alias").value = "Segunda"
    _por_descripcion(cuaderno, "Dirección").value = otra
    _alternancia_red(cuaderno, "base").value = True
    _boton(cuaderno, "Guardar").click()

    assert len(_filas_de_cartera(cuaderno)) == 2
    _copiar_de_fila(cuaderno, "Segunda").click()
    _copiar_de_fila(cuaderno, "Primera").click()

    assert copiados == [otra, WALLET_A]
    assert otra not in _tabla(cuaderno)


def test_sin_carteras_no_hay_botones_copiar_por_fila(settings: Settings) -> None:
    """Sin carteras, el bloque no tiene filas ni enlaces de dirección."""
    cuaderno = build_wallet_registry(settings)

    assert _filas_de_cartera(cuaderno) == []
    assert not any(
        isinstance(w, widgets.Button) and w.description == "Copiar" for w in _walk(cuaderno)
    )


def test_copiar_direccion_con_un_clic(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    """El clic copia la dirección y muestra un aviso de éxito sin exponerla en el HTML."""
    copiados: list[str] = []
    monkeypatch.setattr(wallet_registry, "_copy_text", copiados.append)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A

    _boton(cuaderno, "Copiar dirección").click()

    assert copiados == [WALLET_A]
    salida = _salida(cuaderno)
    assert "cm-banner-ok" in salida
    assert "Dirección copiada." in salida
    assert WALLET_A not in salida


def test_copiar_direccion_sin_espacios_alrededor(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La dirección con espacios alrededor se copia recortada."""
    copiados: list[str] = []
    monkeypatch.setattr(wallet_registry, "_copy_text", copiados.append)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Dirección").value = f"  {WALLET_A}  "

    _boton(cuaderno, "Copiar dirección").click()

    assert copiados == [WALLET_A]


@pytest.mark.parametrize("valor", ["", "   "])
def test_copiar_sin_direccion_avisa_sin_copiar(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, valor: str
) -> None:
    """Sin dirección avisa y no llama a la copia ni lanza excepción."""
    llamadas: list[str] = []
    monkeypatch.setattr(wallet_registry, "_copy_text", llamadas.append)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Dirección").value = valor

    _boton(cuaderno, "Copiar dirección").click()

    assert llamadas == []
    salida = _salida(cuaderno)
    assert "cm-banner-warning" in salida
    assert "No hay dirección que copiar." in salida


def test_copiar_con_error_muestra_el_aviso_saneado(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fallo de copia se sanea con ``render_error`` y oculta secretos y la dirección completa."""

    def falla(_texto: str) -> None:
        raise RuntimeError(f"No se pudo copiar {WALLET_A} con token=secreto-123")

    monkeypatch.setattr(wallet_registry, "_copy_text", falla)
    cuaderno = build_wallet_registry(settings)
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A

    _boton(cuaderno, "Copiar dirección").click()

    salida = _salida(cuaderno)
    # RNF-17: una excepción que no es de dominio muestra el mensaje genérico, sin su texto.
    assert "cm-banner-error" in salida
    assert "No se pudo completar la acción" in salida
    assert WALLET_A not in salida
    assert "secreto-123" not in salida


@pytest.mark.parametrize(
    ("plataforma", "disponibles", "esperado"),
    [
        ("darwin", {}, ["pbcopy"]),
        ("win32", {}, ["clip"]),
        ("linux", {"wl-copy": "/usr/bin/wl-copy", "xclip": "/usr/bin/xclip"}, ["wl-copy"]),
        (
            "linux",
            {"xclip": "/usr/bin/xclip", "xsel": "/usr/bin/xsel"},
            ["xclip", "-selection", "clipboard"],
        ),
        ("linux", {"xsel": "/usr/bin/xsel"}, ["xsel", "--clipboard", "--input"]),
    ],
)
def test_copy_text_elige_la_herramienta_del_sistema(
    monkeypatch: pytest.MonkeyPatch,
    plataforma: str,
    disponibles: dict[str, str],
    esperado: list[str],
) -> None:
    """macOS usa ``pbcopy`` y el resto toma la primera herramienta disponible."""
    ejecutado: dict[str, Any] = {}
    monkeypatch.setattr(clipboard, "sys", SimpleNamespace(platform=plataforma))
    monkeypatch.setattr(clipboard.shutil, "which", disponibles.get)
    monkeypatch.setattr(
        clipboard.subprocess,
        "run",
        lambda comando, **kwargs: ejecutado.update(comando=comando, kwargs=kwargs),
    )

    clipboard.copy_text(WALLET_A)

    assert ejecutado["comando"] == esperado
    assert ejecutado["kwargs"]["input"] == WALLET_A
    assert ejecutado["kwargs"]["check"] is True
    assert ejecutado["kwargs"].get("shell") is not True


def test_copy_text_sin_herramienta_lanza_error_claro(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin herramienta de portapapeles se lanza un ``RuntimeError`` explícito."""
    monkeypatch.setattr(clipboard, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(clipboard.shutil, "which", lambda _nombre: None)

    with pytest.raises(RuntimeError, match="No hay una herramienta de portapapeles disponible"):
        clipboard.copy_text(WALLET_A)


def test_registro_usa_la_copia_compartida() -> None:
    """El registro y el explorador comparten ``copy_text``; ``_copy_text`` sigue como alias."""
    assert wallet_registry._copy_text is clipboard.copy_text


def test_salida_sigue_siendo_el_ultimo_hijo_y_vacia_al_inicio(settings: Settings) -> None:
    """``out`` conserva su posición y valor inicial tras añadir la copia."""
    cuaderno = build_wallet_registry(settings)

    assert isinstance(cuaderno.children[-1], widgets.HTML)
    assert cuaderno.children[-1].value == ""


# --- Botones de alternancia de redes y tokens (Escenarios 1 a 4) -----------------------------


def test_boton_de_red_alterna_y_se_resalta(settings: Settings) -> None:
    """Pulsar activa la red y resalta el botón; otra pulsación lo vuelve neutro."""
    cuaderno = build_wallet_registry(settings)
    boton = _alternancia_red(cuaderno, "base")

    boton.value = True
    assert boton.value is True
    assert theme.TOGGLE_ON_CLASS in boton._dom_classes
    assert theme.TOGGLE_CLASS in boton._dom_classes

    boton.value = False
    assert boton.value is False
    assert theme.TOGGLE_ON_CLASS not in boton._dom_classes


def test_tokens_solo_de_redes_activas_y_se_desmarcan(settings: Settings) -> None:
    """Solo aparecen los tokens de la red activa; al desactivarla dejan de marcarse."""
    cuaderno = build_wallet_registry(settings)
    assert _tokens_visibles(cuaderno) == []

    _alternancia_red(cuaderno, "base").value = True
    visibles = _tokens_visibles(cuaderno)
    assert visibles, "la red base debe mostrar sus tokens"
    assert all(" · base · " in str(b.description) for b in visibles)
    token = _alternancia_token(cuaderno, "USDC_BASE")
    token.value = True

    _alternancia_red(cuaderno, "base").value = False

    assert _tokens_visibles(cuaderno) == []
    assert token.value is False


def test_carga_marca_redes_y_token_y_guardado_los_envia(settings: Settings) -> None:
    """Al cargar una cartera sus redes y tokens aparecen activados; guardar sin cambios los conserva."""
    cartera_id = _cartera_en_base(settings)
    cuaderno = build_wallet_registry(settings)

    _por_descripcion(cuaderno, "Cartera").value = cartera_id

    assert _alternancia_red(cuaderno, "base").value is True
    assert _alternancia_token(cuaderno, "USDC_BASE").value is True
    assert theme.TOGGLE_ON_CLASS in _alternancia_token(cuaderno, "USDC_BASE")._dom_classes

    _boton(cuaderno, "Guardar").click()

    assert "actualizada" in _salida(cuaderno)
    engine = _engine(settings)
    with Session(engine) as session:
        guardada = WalletRegistryService(session).get_wallet(cartera_id)
    engine.dispose()
    assert [n["chain_id"] for n in guardada["networks"]] == [BASE]
    assert [t["contract_address"] for t in guardada["tokens"]] == [CONTRACT_BASE]


def test_fila_de_redes_y_tokens_ajusta_en_filas(settings: Settings) -> None:
    """Las etiquetas «Redes» y «Tokens» ocupan 110 px y sus botones ajustan en fila."""
    cuaderno = build_wallet_registry(settings)

    for etiqueta in ("Redes", "Tokens"):
        fila = _fila_con_etiqueta(cuaderno, etiqueta)
        assert fila.children[0].layout.width == "110px"
        assert fila.children[1].layout.flex_flow == "row wrap"


def test_red_sin_tokens_guarda_sin_tokens(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Una red sin tokens en el catálogo no muestra botones de tokens y la cartera se guarda sin tokens."""
    catalogo_original = WalletRegistryService.list_catalog

    def catalogo_con_red_vacia(self: WalletRegistryService) -> dict[str, Any]:
        catalogo = catalogo_original(self)
        catalogo["networks"] = [*catalogo["networks"], {"chain_id": 999, "name": "vacia"}]
        return catalogo

    monkeypatch.setattr(WalletRegistryService, "list_catalog", catalogo_con_red_vacia)
    cuaderno = build_wallet_registry(settings)
    _alternancia_red(cuaderno, "vacia").value = True
    assert _tokens_visibles(cuaderno) == []

    _por_descripcion(cuaderno, "Alias").value = "Sin tokens"
    _por_descripcion(cuaderno, "Dirección").value = WALLET_A
    _alternancia_red(cuaderno, "vacia").value = False
    _alternancia_red(cuaderno, "base").value = True
    _boton(cuaderno, "Guardar").click()

    assert "dada de alta" in _salida(cuaderno)
    with Session(_engine(settings)) as session:
        guardada = WalletRegistryService(session).list_wallets()[-1]
    assert guardada["tokens"] == []


def test_copiado_vuelve_a_la_direccion_al_reiniciar(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A los 2 segundos vuelve la forma abreviada, sin esperar de verdad."""
    temporizadores: list[dict[str, Any]] = []

    class TemporizadorFalso:
        def __init__(self, intervalo: float, funcion: Any) -> None:
            self.intervalo = intervalo
            self.funcion = funcion
            self.daemon = False
            temporizadores.append({"intervalo": intervalo, "funcion": funcion, "obj": self})

        def start(self) -> None:
            self.iniciado = True

    monkeypatch.setattr(wallet_registry, "_copy_text", lambda _texto: None)
    monkeypatch.setattr(wallet_registry.threading, "Timer", TemporizadorFalso)
    _cartera_en_base(settings, alias="Reinicio")
    cuaderno = build_wallet_registry(settings)
    enlace = _copiar_de_fila(cuaderno, "Reinicio")

    enlace.click()

    assert enlace.description == "Copiado ✓"
    (temporizador,) = temporizadores
    assert temporizador["intervalo"] == 2.0
    assert temporizador["obj"].daemon is True
    assert temporizador["obj"].iniciado is True

    temporizador["funcion"]()

    assert enlace.description == "0x1111…1111"


def test_reinicio_no_cambia_un_texto_que_ya_no_es_copiado(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si el enlace ya no muestra «Copiado ✓» al vencer el plazo, no se toca."""
    pendientes: list[Any] = []
    monkeypatch.setattr(
        wallet_registry, "_schedule_copy_reset", lambda b, o: pendientes.append((b, o))
    )
    monkeypatch.setattr(wallet_registry, "_copy_text", lambda _texto: None)
    _cartera_en_base(settings, alias="Otro")
    cuaderno = build_wallet_registry(settings)
    enlace = _copiar_de_fila(cuaderno, "Otro")
    enlace.click()
    enlace.description = "texto nuevo"

    (boton, original) = pendientes[0]
    monkeypatch.setattr(wallet_registry.threading, "Timer", _TimerInmediato)
    wallet_registry._schedule_copy_reset(boton, original)

    assert enlace.description == "texto nuevo"


class _TimerInmediato:
    """Sustituto de ``threading.Timer`` que ejecuta el callback al instante, sin esperas."""

    def __init__(self, _intervalo: float, funcion: Any) -> None:
        self.funcion = funcion
        self.daemon = False

    def start(self) -> None:
        self.funcion()


def test_columnas_con_mismo_reparto_y_redes_y_direccion_centradas(settings: Settings) -> None:
    """Escenario 1: cabecera y filas usan ``CELL_LAYOUT``; «Redes» y «Dirección» van centradas."""
    _cartera_en_base(settings, alias="Columnas")
    cuaderno = build_wallet_registry(settings)
    cabecera = _bloque_tabla(cuaderno).children[1]
    fila = _filas_de_cartera(cuaderno)[0]

    for celda in cabecera.children:
        assert celda.layout.flex == theme.CELL_LAYOUT.flex == "1 1 0"
        assert celda.layout.min_width == theme.CELL_LAYOUT.min_width == "0"
    for celda in fila.children:
        assert celda.layout.flex == "1 1 0"
        assert celda.layout.min_width == "0"

    centradas = {"cm-cell-center"}
    assert centradas <= set(cabecera.children[1]._dom_classes)
    assert centradas <= set(cabecera.children[2]._dom_classes)
    assert not centradas & set(cabecera.children[0]._dom_classes)
    assert not centradas & set(cabecera.children[3]._dom_classes)
    assert centradas <= set(fila.children[1]._dom_classes)
    assert centradas <= set(fila.children[2]._dom_classes)
    assert not centradas & set(fila.children[0]._dom_classes)
    assert not centradas & set(fila.children[3]._dom_classes)
    assert isinstance(fila.children[2].children[0], widgets.Button)
    assert "cm-address-link" in fila.children[2].children[0]._dom_classes
    assert ".cm-cell-center" in theme.CSS
