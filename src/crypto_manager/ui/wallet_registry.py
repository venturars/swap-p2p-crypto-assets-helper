"""Cuaderno de registro de carteras: alta, edición y baja con confirmación.

Solo presenta lo que devuelve ``WalletRegistryService``. No importa modelos, Web3 ni
blockchain: el catálogo de redes y tokens llega de ``list_catalog``. Las direcciones
se muestran abreviadas (primeros 6 y últimos 4 caracteres) en mensajes y tablas.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.schemas import WalletCreate, WalletEdit, WalletToken
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui.theme import (
    ACTION_LAYOUT,
    BUTTON_CLASS_DEACTIVATE,
    BUTTON_LAYOUT,
    CELL_LAYOUT,
    CONFIRM_LAYOUT,
    FIELD_LAYOUT,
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

NEW_WALLET = "nueva"
REGISTERED_TITLE = "Carteras registradas"
FORM_TITLE = "Datos de la cartera"
PENDING_DEACTIVATION = (
    "Pulse «Confirmar baja» para dar de baja la cartera. "
    "Sus datos quedan bloqueados por el plazo legal."
)
_ADDRESS_PATTERN = re.compile(r"0x[0-9a-fA-F]{40}")
_CLIPBOARD_TOOLS = (
    ("wl-copy",),
    ("xclip", "-selection", "clipboard"),
    ("xsel", "--clipboard", "--input"),
)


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


def _copy_text(text: str) -> None:
    """Copia texto al portapapeles local con una herramienta del sistema, sin dependencias nuevas."""
    if sys.platform == "darwin":
        comando = ["pbcopy"]
    elif sys.platform.startswith("win"):
        comando = ["clip"]
    else:
        comando = next(
            (list(partes) for partes in _CLIPBOARD_TOOLS if shutil.which(partes[0])),
            [],
        )
    if not comando:
        raise RuntimeError("No hay una herramienta de portapapeles disponible en este sistema.")
    subprocess.run(comando, input=text, text=True, check=True, timeout=5)


_COLUMNAS = ("Alias", "Redes", "Dirección", "Tokens")
_FILA_LAYOUT = widgets.Layout(width="100%", align_items="center")


def _celdas_de(wallet: dict[str, Any]) -> tuple[str, str, str, str]:
    """HTML de las cuatro celdas de una cartera; la dirección sale abreviada."""
    return (
        _esc(wallet["alias"]),
        "".join(badge(n["name"], "network") for n in wallet["networks"]) or "—",
        mono(_abbrev(wallet["display_address"])),
        "".join(badge(t["asset_code"] or "—", "token") for t in wallet["tokens"]) or "—",
    )


def render_wallet_table(wallets: list[dict[str, Any]]) -> str:
    """Tabla HTML de solo lectura de las carteras activas, con la dirección abreviada.

    Sin carteras muestra el estado vacío con el mismo aviso de siempre.
    """
    if not wallets:
        return empty_state("No hay carteras activas registradas.")
    rows = ["".join(f"<td>{celda}</td>" for celda in _celdas_de(w)) for w in wallets]
    return table_html(list(_COLUMNAS), rows)


def _celda(valor_html: str) -> widgets.HTML:
    """Celda de una fila de widgets; el valor ya viene escapado o es HTML propio."""
    celda = widgets.HTML(value=valor_html, layout=CELL_LAYOUT)
    celda.add_class("cm-cell")
    return celda


def _wallet_rows(
    wallets: list[dict[str, Any]], on_copy: Callable[[str], None]
) -> list[widgets.Widget]:
    """Cabecera y una fila por cartera; cada fila lleva su botón «Copiar».

    La dirección completa solo viaja al manejador ``on_copy``; el HTML visible muestra la
    forma abreviada.
    """
    cabecera = widgets.HBox(
        [_celda(_esc(c)) for c in _COLUMNAS] + [_celda("")], layout=_FILA_LAYOUT
    )
    for clase in ("cm-row", "cm-row-head", "cm-table"):
        cabecera.add_class(clase)
    filas: list[widgets.Widget] = [cabecera]
    for wallet in wallets:
        direccion = wallet["display_address"]
        copiar = widgets.Button(
            description="Copiar", style=button_style("neutral"), layout=BUTTON_LAYOUT
        )
        copiar.on_click(lambda _, texto=direccion: on_copy(texto))
        fila = widgets.HBox([_celda(c) for c in _celdas_de(wallet)] + [copiar], layout=_FILA_LAYOUT)
        fila.add_class("cm-row")
        filas.append(fila)
    return filas


def _registered_children(
    wallets: list[dict[str, Any]], on_copy: Callable[[str], None]
) -> list[widgets.Widget]:
    """Título «Carteras registradas», seguido de las filas o del estado vacío."""
    titulo = widgets.HTML(value=f'<div class="cm-card-title">{_esc(REGISTERED_TITLE)}</div>')
    if not wallets:
        return [titulo, widgets.HTML(value=render_wallet_table([]))]
    return [titulo, *_wallet_rows(wallets, on_copy)]


def render_result(message: str, ok: bool) -> str:
    """Resultado de una acción en un banner verde o rojo, con el mensaje escapado."""
    return status_banner(message, "ok" if ok else "error")


def render_error(exc: Exception) -> str:
    """Error saneado: sin credenciales y con las direcciones abreviadas."""
    message = _abbreviate_addresses(redact_text(str(exc)))
    return render_result(f"Error: {message}", ok=False)


def _wallet_option_label(wallet: dict[str, Any]) -> str:
    networks = ", ".join(n["name"] for n in wallet["networks"]) or "sin redes"
    return f"{wallet['alias']} · {networks} · {_abbrev(wallet['display_address'])}"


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
    """Construye el cuaderno de registro: selector, formulario, tabla y acciones."""
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    with Session(engine) as session:
        service = WalletRegistryService(session)
        catalog = service.list_catalog()
        wallets = service.list_wallets()

    loading = {"active": False}
    wallet_list: dict[str, Any] = {"items": wallets}

    def _selector_options(items: list[dict[str, Any]]) -> list[tuple[str, Any]]:
        return [("Nueva cartera", NEW_WALLET)] + [(_wallet_option_label(w), w["id"]) for w in items]

    selector = widgets.Dropdown(
        options=_selector_options(wallets),
        value=wallets[0]["id"] if wallets else NEW_WALLET,
        description="Cartera",
        style=field_style(),
        layout=FIELD_LAYOUT,
    )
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
    networks = widgets.SelectMultiple(
        options=[(n["name"], n["chain_id"]) for n in catalog["networks"]],
        description="Redes",
        rows=len(catalog["networks"]) or 1,
        style=field_style(),
        layout=FIELD_LAYOUT,
    )
    tokens = widgets.SelectMultiple(
        options=[], description="Tokens", rows=4, style=field_style(), layout=FIELD_LAYOUT
    )
    save_button = widgets.Button(
        description="Guardar", style=button_style("primary"), layout=BUTTON_LAYOUT
    )
    deactivate_button = widgets.Button(
        description="Dar de baja", style=button_style("deactivate"), layout=BUTTON_LAYOUT
    )
    deactivate_button.add_class(BUTTON_CLASS_DEACTIVATE)
    confirm_button = widgets.Button(
        description="Confirmar baja", style=button_style("danger"), layout=CONFIRM_LAYOUT
    )
    copy_button = widgets.Button(
        description="Copiar dirección", style=button_style("neutral"), layout=BUTTON_LAYOUT
    )
    out = widgets.HTML(value="")

    def _current_wallet() -> dict[str, Any] | None:
        for wallet in wallet_list["items"]:
            if wallet["id"] == selector.value:
                return wallet
        return None

    def _refresh_tokens(followed: set[str] | None = None) -> None:
        """Opciones de token limitadas a las redes elegidas.

        Sin ``followed`` conserva los tokens elegidos que siguen siendo válidos; con él
        selecciona exactamente esos (carga de una cartera).
        """
        options = _token_options(catalog, tuple(networks.value))
        allowed = {value for _, value in options}
        keep = followed if followed is not None else set(tokens.value)
        tokens.options = options
        tokens.value = (
            tuple(v for v in allowed if v in keep)
            if followed is not None
            else tuple(v for v in tokens.value if v in allowed)
        )

    def _on_networks(change: dict[str, Any]) -> None:
        if change["name"] == "value" and not loading["active"]:
            _refresh_tokens()

    def _fill_form(wallet: dict[str, Any] | None) -> None:
        """Carga el formulario con una cartera o lo deja vacío para una alta."""
        loading["active"] = True
        try:
            confirm_button.layout.display = "none"
            if wallet is None:
                alias.value = ""
                address.value = ""
                address.disabled = False
                networks.value = ()
                tokens.options = []
                tokens.value = ()
                deactivate_button.disabled = True
            else:
                alias.value = wallet["alias"]
                address.value = wallet["display_address"]
                address.disabled = True
                networks.value = tuple(n["chain_id"] for n in wallet["networks"])
                deactivate_button.disabled = False
                _refresh_tokens(
                    {_token_key(t["chain_id"], t["contract_address"]) for t in wallet["tokens"]}
                )
        finally:
            loading["active"] = False

    def _selected_tokens() -> list[WalletToken]:
        result = []
        for value in tokens.value:
            chain_text, contract = value.split(":", 1)
            result.append(WalletToken(chain_id=int(chain_text), contract_address=contract))
        return result

    def _reload(selected: Any) -> None:
        """Vuelve a leer las carteras activas y deja seleccionada la indicada."""
        with Session(engine) as session:
            items = WalletRegistryService(session).list_wallets()
        wallet_list["items"] = items
        loading["active"] = True
        try:
            selector.options = _selector_options(items)
            selector.value = selected
        finally:
            loading["active"] = False
        table.children = _registered_children(items, _copy_row)
        _fill_form(_current_wallet())

    def _on_selector(change: dict[str, Any]) -> None:
        if change["name"] == "value" and not loading["active"]:
            out.value = ""
            _fill_form(_current_wallet())

    def _on_save(_: Any) -> None:
        try:
            with Session(engine) as session:
                service = WalletRegistryService(session)
                if selector.value == NEW_WALLET:
                    data = WalletCreate(
                        alias=alias.value,
                        address=address.value,
                        chain_ids=list(networks.value),
                        tokens=_selected_tokens(),
                    )
                    created = service.register_wallet(data, reason="alta desde el cuaderno")
                    session.commit()
                    message = f"Cartera «{created['alias']}» dada de alta."
                    selected: Any = created["id"]
                else:
                    data_edit = WalletEdit(
                        alias=alias.value,
                        chain_ids=list(networks.value),
                        tokens=_selected_tokens(),
                    )
                    edited = service.edit_wallet(
                        selector.value, data_edit, reason="edición desde el cuaderno"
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
        wallet_id = selector.value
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
        _reload(NEW_WALLET)

    def _on_copy(_: Any) -> None:
        texto = address.value.strip()
        if not texto:
            out.value = status_banner("No hay dirección que copiar.", "warning")
            return
        _copiar_y_avisar(texto)

    def _copy_row(direccion: str) -> None:
        """Copia la dirección completa de una fila de la tabla; no la deja en el HTML."""
        _copiar_y_avisar(direccion)

    def _copiar_y_avisar(texto: str) -> None:
        try:
            _copy_text(texto)
        except Exception as exc:
            out.value = render_error(exc)
            return
        out.value = status_banner("Dirección copiada.", "ok")

    table = widgets.VBox(_registered_children(wallets, _copy_row), layout={"width": "100%"})
    table.add_class("cm-card")

    networks.observe(_on_networks, names="value")
    selector.observe(_on_selector, names="value")
    save_button.on_click(_on_save)
    deactivate_button.on_click(_on_deactivate)
    confirm_button.on_click(_on_confirm)
    copy_button.on_click(_on_copy)
    _fill_form(_current_wallet())

    form_title = widgets.HTML(value=f'<div class="cm-card-title">{_esc(FORM_TITLE)}</div>')
    copy_row = widgets.HBox([copy_button], layout=ACTION_LAYOUT)
    actions = widgets.HBox([save_button, deactivate_button, confirm_button], layout=ACTION_LAYOUT)
    form = widgets.VBox(
        [
            form_title,
            selector,
            alias,
            address,
            networks,
            tokens,
            copy_row,
            actions,
        ],
        layout={"padding": "0", "width": "100%"},
    )
    form.add_class("cm-card")

    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Registro de carteras",
                    "Alta, edición y baja de carteras propias. Solo lee y escribe la base local.",
                )
            ),
            table,
            form,
            out,
        ],
        layout={"padding": "8px"},
    )


def show_wallet_registry(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el cuaderno de registro; Jupyter lo muestra como resultado de la celda."""
    return build_wallet_registry(settings)
