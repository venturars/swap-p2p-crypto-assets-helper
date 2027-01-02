"""Cuaderno de registro de carteras: alta, edición y baja con confirmación.

Solo presenta lo que devuelve ``WalletRegistryService``. No importa modelos, Web3 ni
blockchain: el catálogo de redes y tokens llega de ``list_catalog``. Las direcciones
se muestran abreviadas (primeros 6 y últimos 4 caracteres) en mensajes y tablas.
"""

from __future__ import annotations

import html
import re
import threading
from collections.abc import Callable
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.schemas import WalletCreate, WalletEdit, WalletToken
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui.clipboard import copy_text
from crypto_manager.ui.errors import error_message
from crypto_manager.ui.theme import (
    ACTION_LAYOUT,
    BUTTON_CLASS_DEACTIVATE,
    BUTTON_LAYOUT,
    CELL_LAYOUT,
    CONFIRM_LAYOUT,
    FIELD_LAYOUT,
    LABEL_LAYOUT,
    LINK_CLASS,
    ROW_SELECTED_CLASS,
    SELECTION_LIST_CLASS,
    SELECTION_LIST_LAYOUT,
    badge,
    button_style,
    empty_state,
    field_style,
    header,
    mono,
    status_banner,
    style_tag,
    table_html,
)
from crypto_manager.ui.threads import main_thread_dispatcher

COPIADO_TEXTO = "Copiado ✓"
COPY_RESET_SECONDS = 2.0
REGISTERED_TITLE = "Carteras registradas"
FORM_TITLE = "Datos de la cartera"
PENDING_DEACTIVATION = (
    "Pulse «Confirmar baja» para dar de baja la cartera. "
    "Sus datos quedan bloqueados por el plazo prudencial de seis años."
)
_SELECT_HINT = "Los tokens se muestran solo de las redes seleccionadas."
_SELECCIONAR = "Seleccionar"
_QUITAR_SELECCION = "Quitar selección"
_SELECCIONADO = "Seleccionado"
_BUTTON_OPTION_LAYOUT = widgets.Layout(width="auto", min_width="140px")
_ADDRESS_PATTERN = re.compile(r"0x[0-9a-fA-F]{40}")


def _esc(value: Any) -> str:
    """Escapa cualquier valor procedente de la base antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _abbrev(address: str | None) -> str:
    """Dirección abreviada: primeros 6 y últimos 4 caracteres."""
    if not address:
        return "sin dirección"
    if len(address) <= 12:
        return address
    return f"{address[:6]}…{address[-4:]}"


def _abbreviate_addresses(text: str) -> str:
    """Sustituye cada dirección completa de un texto por su forma abreviada."""
    return _ADDRESS_PATTERN.sub(lambda match: _abbrev(match.group(0)), text)


def _token_key(chain_id: int, contract_address: str) -> str:
    return f"{chain_id}:{contract_address}"


_copy_text = copy_text


_COLUMNAS = ("Alias", "Redes", "Dirección", "Tokens")
_COLUMNAS_CENTRADAS = ("Redes", "Dirección")
_FILA_LAYOUT = widgets.Layout(width="100%", align_items="center")


def _celdas_de(wallet: dict[str, Any]) -> tuple[str, str, str]:
    """HTML de alias, redes y tokens de una cartera; los valores se escapan o son distintivos."""
    return (
        _esc(wallet["alias"]),
        "".join(badge(n["name"], "network") for n in wallet["networks"]) or "—",
        "".join(badge(t["asset_code"] or "—", "token") for t in wallet["tokens"]) or "—",
    )


def render_wallet_table(wallets: list[dict[str, Any]]) -> str:
    """Tabla HTML de solo lectura de las carteras activas, con la dirección abreviada.

    Sin carteras muestra el estado vacío con el mismo aviso de siempre.
    """
    if not wallets:
        return empty_state("No hay carteras activas registradas.")
    rows = []
    for wallet in wallets:
        alias, redes, tokens = _celdas_de(wallet)
        direccion = mono(_abbrev(wallet["display_address"]))
        rows.append(f"<td>{alias}</td><td>{redes}</td><td>{direccion}</td><td>{tokens}</td>")
    return table_html(list(_COLUMNAS), rows)


def _celda(valor_html: str, centrada: bool = False) -> widgets.HTML:
    """Celda de una fila de widgets; el valor ya viene escapado o es HTML propio."""
    celda = widgets.HTML(value=valor_html, layout=CELL_LAYOUT)
    celda.add_class("cm-cell")
    if centrada:
        celda.add_class("cm-cell-center")
    return celda


def _contenedor(widget: widgets.Widget, centrada: bool = False) -> widgets.HBox:
    """Celda que envuelve un widget interactivo, con el mismo reparto de ancho que el texto."""
    celda = widgets.HBox([widget], layout=CELL_LAYOUT)
    celda.add_class("cm-cell")
    if centrada:
        celda.add_class("cm-cell-center")
    return celda


def _selection_rows(
    options: list[tuple[str, Any]],
    selected: set[Any],
    on_toggle: Callable[[Any], None],
    empty: str,
) -> list[widgets.Widget]:
    """Una fila por opción, con «Seleccionar» o «Quitar selección» y la elegida resaltada."""
    filas: list[widgets.Widget] = []
    for etiqueta, clave in options:
        activo = clave in selected
        boton = widgets.Button(
            description=_QUITAR_SELECCION if activo else _SELECCIONAR,
            style=button_style("selected" if activo else "neutral"),
            layout=_BUTTON_OPTION_LAYOUT,
        )
        boton.on_click(lambda _b, key=clave: on_toggle(key))
        fila = widgets.HBox([_celda(_esc(etiqueta)), _contenedor(boton)], layout=_FILA_LAYOUT)
        fila.add_class("cm-row")
        if activo:
            fila.add_class(ROW_SELECTED_CLASS)
        filas.append(fila)
    return filas or [widgets.HTML(value=empty_state(empty))]


def _wallet_rows(
    wallets: list[dict[str, Any]],
    on_copy: Callable[[str], bool],
    selected: int | None,
    on_select: Callable[[int], None],
) -> list[widgets.Widget]:
    """Cabecera y una fila por cartera; la elegida se resalta y carga en el formulario.

    La dirección abreviada es un enlace que copia la completa. El control de selección
    sigue el patrón de los exploradores: «Seleccionar» o «Seleccionado» y fila resaltada.
    """
    cabecera = widgets.HBox(
        [_celda(""), *[_celda(_esc(c), centrada=c in _COLUMNAS_CENTRADAS) for c in _COLUMNAS]],
        layout=_FILA_LAYOUT,
    )
    for clase in ("cm-row", "cm-row-head", "cm-table"):
        cabecera.add_class(clase)
    filas: list[widgets.Widget] = [cabecera]
    for wallet in wallets:
        direccion = wallet["display_address"]
        alias, redes, tokens = _celdas_de(wallet)
        is_selected = wallet["id"] == selected
        seleccion = widgets.Button(
            description=_SELECCIONADO if is_selected else _SELECCIONAR,
            tooltip="Ver y editar esta cartera",
            style=button_style("selected" if is_selected else "neutral"),
            layout=widgets.Layout(width="auto"),
        )
        seleccion.on_click(lambda _b, wid=wallet["id"]: on_select(wid))
        enlace = widgets.Button(description=_abbrev(direccion), layout=widgets.Layout(width="auto"))
        enlace.add_class(LINK_CLASS)

        def _al_pulsar(_: Any, texto: str = direccion, boton: widgets.Button = enlace) -> None:
            if on_copy(texto):
                boton.description = COPIADO_TEXTO
                _schedule_copy_reset(boton, _abbrev(texto))

        enlace.on_click(_al_pulsar)
        fila = widgets.HBox(
            [
                _contenedor(seleccion),
                _celda(alias),
                _celda(redes, centrada=True),
                _contenedor(enlace, centrada=True),
                _celda(tokens),
            ],
            layout=_FILA_LAYOUT,
        )
        fila.add_class("cm-row")
        if is_selected:
            fila.add_class(ROW_SELECTED_CLASS)
        filas.append(fila)
    return filas


def _registered_children(
    wallets: list[dict[str, Any]],
    on_copy: Callable[[str], bool],
    selected: int | None,
    on_select: Callable[[int], None],
) -> list[widgets.Widget]:
    """Filas de carteras, o el estado vacío cuando no hay ninguna activa."""
    if not wallets:
        return [widgets.HTML(value=render_wallet_table([]))]
    return _wallet_rows(wallets, on_copy, selected, on_select)


def render_result(message: str, ok: bool) -> str:
    """Resultado de una acción en un banner verde o rojo, con el mensaje escapado."""
    return status_banner(message, "ok" if ok else "error")


def render_error(exc: Exception) -> str:
    """Error saneado con el criterio común de ``ui/errors.py`` (RNF-17) y direcciones abreviadas.

    Una excepción que no es de dominio ni de validación, como las de SQLAlchemy, muestra el
    mensaje genérico y no su texto original.
    """
    message = _abbreviate_addresses(error_message(exc))
    return render_result(f"Error: {message}", ok=False)


def _schedule_copy_reset(boton: widgets.Button, original: str) -> threading.Timer:
    """Vuelve a ``original`` a los segundos, solo si el enlace sigue mostrando «Copiado ✓».

    El temporizador es un hilo ``daemon``: no retiene el proceso al cerrar el cuaderno.
    """

    en_principal = main_thread_dispatcher()

    def _restaurar() -> None:
        def orden() -> None:
            if boton.description == COPIADO_TEXTO:
                boton.description = original

        en_principal(orden)

    temporizador = threading.Timer(COPY_RESET_SECONDS, _restaurar)
    temporizador.daemon = True
    temporizador.start()
    return temporizador


def _token_options(catalog: dict[str, Any], chain_ids: tuple[int, ...]) -> list[tuple[str, str]]:
    """Opciones de token limitadas a las redes elegidas."""
    return [
        (
            f"{t['asset_code']} · {t['network']} · {_abbrev(t['contract_address'])}",
            _token_key(t["chain_id"], t["contract_address"]),
        )
        for t in catalog["tokens"]
        if t["chain_id"] in chain_ids
    ]


def build_wallet_registry(settings: Settings | None = None) -> widgets.VBox:
    """Construye el cuaderno de registro: tabla, formulario y acciones."""
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    with Session(engine) as session:
        service = WalletRegistryService(session)
        catalog = service.list_catalog()
        wallets = service.list_wallets()

    wallet_list: dict[str, Any] = {"items": wallets}
    state: dict[str, Any] = {"selected": wallets[0]["id"] if wallets else None}
    selected_networks: set[int] = set()
    selected_tokens: set[str] = set()

    alias = widgets.Text(
        description="Alias",
        placeholder="Nombre de la cartera",
        style=field_style(),
        layout=FIELD_LAYOUT,
    )
    address = widgets.Text(
        description="Dirección", placeholder="0x…", style=field_style(), layout=FIELD_LAYOUT
    )
    address.add_class("cm-mono")
    network_options = [(n["name"], n["chain_id"]) for n in catalog["networks"]]
    networks_box = widgets.VBox([], layout=SELECTION_LIST_LAYOUT)
    networks_box.add_class(SELECTION_LIST_CLASS)
    tokens_box = widgets.VBox([], layout=SELECTION_LIST_LAYOUT)
    tokens_box.add_class(SELECTION_LIST_CLASS)
    hint = widgets.HTML(value=f'<div class="cm-empty">{_esc(_SELECT_HINT)}</div>')
    save_button = widgets.Button(
        description="Guardar", icon="save", style=button_style("primary"), layout=BUTTON_LAYOUT
    )
    new_button = widgets.Button(
        description="Nueva cartera", style=button_style("neutral"), layout=BUTTON_LAYOUT
    )
    deactivate_button = widgets.Button(
        description="Dar de baja", style=button_style("deactivate"), layout=BUTTON_LAYOUT
    )
    deactivate_button.add_class(BUTTON_CLASS_DEACTIVATE)
    confirm_button = widgets.Button(
        description="Confirmar baja", style=button_style("danger"), layout=CONFIRM_LAYOUT
    )
    out = widgets.HTML(value="")

    def _current_wallet() -> dict[str, Any] | None:
        return next((w for w in wallet_list["items"] if w["id"] == state["selected"]), None)

    def _selected_networks() -> tuple[int, ...]:
        return tuple(chain for _, chain in network_options if chain in selected_networks)

    def _visible_tokens() -> list[tuple[str, str]]:
        return _token_options(catalog, _selected_networks())

    def _selected_tokens() -> list[WalletToken]:
        result = []
        for _, clave in _visible_tokens():
            if clave in selected_tokens:
                chain_text, contract = clave.split(":", 1)
                result.append(WalletToken(chain_id=int(chain_text), contract_address=contract))
        return result

    def _render_networks() -> None:
        networks_box.children = _selection_rows(
            network_options, selected_networks, _toggle_network, "No hay redes en el catálogo."
        )

    def _render_tokens() -> None:
        tokens_box.children = _selection_rows(
            _visible_tokens(), selected_tokens, _toggle_token, "Seleccione primero una red."
        )

    def _toggle_network(chain_id: int) -> None:
        if chain_id in selected_networks:
            selected_networks.remove(chain_id)
        else:
            selected_networks.add(chain_id)
        # Al quitar una red, sus tokens dejan de estar seleccionados.
        visibles = {clave for _, clave in _visible_tokens()}
        selected_tokens.intersection_update(visibles)
        _render_networks()
        _render_tokens()

    def _toggle_token(clave: str) -> None:
        if clave in selected_tokens:
            selected_tokens.remove(clave)
        else:
            selected_tokens.add(clave)
        _render_tokens()

    def _form_title(wallet: dict[str, Any] | None) -> str:
        texto = "Nueva cartera" if wallet is None else f"Editar «{wallet['alias']}»"
        return f'<div class="cm-card-title">{_esc(texto)}</div>'

    def _fill_form(wallet: dict[str, Any] | None) -> None:
        """Carga el formulario con una cartera o lo deja vacío para una alta."""
        confirm_button.layout.display = "none"
        form_title.value = _form_title(wallet)
        if wallet is None:
            alias.value = ""
            address.value = ""
            address.disabled = False
            selected_networks.clear()
            selected_tokens.clear()
            deactivate_button.disabled = True
        else:
            alias.value = wallet["alias"]
            address.value = wallet["display_address"]
            address.disabled = True
            selected_networks.clear()
            selected_networks.update(n["chain_id"] for n in wallet["networks"])
            selected_tokens.clear()
            selected_tokens.update(
                _token_key(t["chain_id"], t["contract_address"]) for t in wallet["tokens"]
            )
            deactivate_button.disabled = False
        _render_networks()
        _render_tokens()

    def _refresh_table() -> None:
        table.children = _registered_children(
            wallet_list["items"], _copy_row, state["selected"], _select_wallet
        )

    def _select_wallet(wallet_id: int) -> None:
        """Marca la fila pulsada, la resalta y carga la cartera en el formulario."""
        state["selected"] = wallet_id
        out.value = ""
        _refresh_table()
        _fill_form(_current_wallet())

    def _new_wallet(_: Any) -> None:
        """Deja el formulario listo para dar de alta otra cartera."""
        state["selected"] = None
        out.value = ""
        _refresh_table()
        _fill_form(None)

    def _reload(selected: int | None) -> None:
        """Vuelve a leer las carteras activas y deja seleccionada la indicada."""
        with Session(engine) as session:
            items = WalletRegistryService(session).list_wallets()
        wallet_list["items"] = items
        state["selected"] = selected
        _refresh_table()
        _fill_form(_current_wallet())

    def _on_save(_: Any) -> None:
        try:
            with Session(engine) as session:
                service = WalletRegistryService(session)
                if state["selected"] is None:
                    data = WalletCreate(
                        alias=alias.value,
                        address=address.value,
                        chain_ids=list(_selected_networks()),
                        tokens=_selected_tokens(),
                    )
                    created = service.register_wallet(data, reason="alta desde el cuaderno")
                    session.commit()
                    message = f"Cartera «{created['alias']}» dada de alta."
                    selected: int | None = created["id"]
                else:
                    data_edit = WalletEdit(
                        alias=alias.value,
                        chain_ids=list(_selected_networks()),
                        tokens=_selected_tokens(),
                    )
                    edited = service.edit_wallet(
                        state["selected"], data_edit, reason="edición desde el cuaderno"
                    )
                    session.commit()
                    message = f"Cartera «{edited['alias']}» actualizada."
                    selected = edited["id"]
        except Exception as exc:
            out.value = render_error(exc)
            return
        out.value = render_result(message, ok=True)
        _reload(selected)

    def _on_deactivate(_: Any) -> None:
        confirm_button.layout.display = ""
        out.value = status_banner(PENDING_DEACTIVATION, "warning")

    def _on_confirm(_: Any) -> None:
        wallet_id = state["selected"]
        if wallet_id is None:
            return
        confirm_button.layout.display = "none"
        try:
            with Session(engine) as session:
                WalletRegistryService(session).deactivate_wallet(
                    wallet_id, confirm=True, reason="baja desde el cuaderno"
                )
                session.commit()
        except Exception as exc:
            out.value = render_error(exc)
            return
        out.value = render_result("Cartera dada de baja.", ok=True)
        _reload(None)

    def _on_copy(_: Any) -> None:
        texto = address.value.strip()
        if not texto:
            out.value = status_banner("No hay dirección que copiar.", "warning")
            return
        _copiar_y_avisar(texto)

    def _copy_row(direccion: str) -> bool:
        """Copia la dirección completa de una fila; devuelve si la copia salió bien."""
        return _copiar_y_avisar(direccion)

    def _copiar_y_avisar(texto: str) -> bool:
        try:
            _copy_text(texto)
        except Exception as exc:
            out.value = render_error(exc)
            return False
        out.value = status_banner("Dirección copiada.", "ok")
        return True

    table = widgets.VBox(
        _registered_children(wallets, _copy_row, state["selected"], _select_wallet),
        layout={"width": "100%"},
    )
    table.add_class("cm-card")

    save_button.on_click(_on_save)
    new_button.on_click(_new_wallet)
    deactivate_button.on_click(_on_deactivate)
    confirm_button.on_click(_on_confirm)
    copy_button = widgets.Button(
        description="Copiar dirección", style=button_style("neutral"), layout=BUTTON_LAYOUT
    )
    copy_button.on_click(_on_copy)

    form_title = widgets.HTML(value="")
    networks_row = widgets.HBox(
        [widgets.HTML(value=_esc("Redes"), layout=LABEL_LAYOUT), networks_box],
        layout=_FILA_LAYOUT,
    )
    tokens_row = widgets.HBox(
        [widgets.HTML(value=_esc("Tokens"), layout=LABEL_LAYOUT), tokens_box],
        layout=_FILA_LAYOUT,
    )
    copy_row = widgets.HBox([copy_button], layout=ACTION_LAYOUT)
    actions = widgets.HBox(
        [save_button, new_button, deactivate_button, confirm_button], layout=ACTION_LAYOUT
    )
    form = widgets.VBox(
        [
            form_title,
            alias,
            address,
            networks_row,
            tokens_row,
            hint,
            copy_row,
            actions,
        ],
        layout={"padding": "0", "width": "100%"},
    )
    form.add_class("cm-card")
    _fill_form(_current_wallet())

    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Registro de carteras",
                    "Alta, edición y baja de carteras propias. Solo lee y escribe la base local.",
                )
            ),
            widgets.HTML(value=f"<h4>{_esc(REGISTERED_TITLE)}</h4>"),
            table,
            widgets.HTML(value=f"<h4>{_esc(FORM_TITLE)}</h4>"),
            form,
            out,
        ],
        layout={"padding": "8px"},
    )


def show_wallet_registry(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el cuaderno de registro; Jupyter lo muestra como resultado de la celda."""
    return build_wallet_registry(settings)
