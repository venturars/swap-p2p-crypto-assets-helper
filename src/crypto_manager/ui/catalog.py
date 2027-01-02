"""Cuaderno del catálogo de redes y tokens: alta, edición, baja y prueba del RPC.

Solo llama a ``CatalogService``. No importa modelos, blockchain ni web3. La URL del RPC se
edita en el formulario y se enmascara en la tabla, los avisos y los errores. Cada acción abre
una ``Session``, confirma si escribe y muestra el error con el criterio común de ``ui/errors.py``,
enmascarando además cualquier URL del RPC.
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from datetime import date
from typing import Any
from urllib.parse import urlsplit

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.catalog import CatalogService
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import NetworkCreate, TokenCreate
from crypto_manager.ui.errors import error_message
from crypto_manager.ui.theme import (
    ACTION_LAYOUT,
    BUTTON_CLASS_DEACTIVATE,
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

NEW = "nuevo"
_URL_PATTERN = re.compile(r"https?://\S+")
PENDING_DEACTIVATION = "Pulse «Confirmar baja» para dar de baja la entrada. Los datos se conservan."


def _sanear(texto: str) -> str:
    """Sustituye cualquier URL por ``<endpoint>`` y después redacta credenciales."""
    return redact_text(_URL_PATTERN.sub("<endpoint>", texto))


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _parse_start_date(texto: str) -> date | None:
    """Fecha AAAA-MM-DD de inicio de sincronización, o None para empezar en el bloque 0."""
    value = texto.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(
            "Inicio debe tener el formato AAAA-MM-DD o quedar vacío", code="FECHA_NO_VALIDA"
        ) from exc


def _estado(activo: bool) -> str:
    return badge("activa", "network") if activo else badge("inactiva", "inactive")


def _mask_url(value: Any) -> str:
    """Muestra esquema y host sin ruta ni consulta, para no exponer claves en la tabla."""
    parts = urlsplit(str(value or ""))
    if not parts.scheme or not parts.netloc:
        return "—"
    base = f"{parts.scheme}://{parts.netloc}"
    return f"{base}/…" if parts.path or parts.query else base


def render_network_table(networks: list[dict[str, Any]]) -> str:
    """Tabla de redes del catálogo, activas e inactivas, con el RPC enmascarado."""
    if not networks:
        return empty_state("No hay redes en el catálogo.")
    rows = [
        f"<td>{_esc(n['name'])}</td><td>{_esc(n['chain_id'])}</td>"
        f"<td>{_esc(n['explorer_url'])}</td>"
        f"<td>{mono(_mask_url(n['rpc_url']))}</td>"
        f"<td>{_esc(n['sync_start_date'].isoformat() if n['sync_start_date'] else 'bloque 0')}</td>"
        f"<td>{_estado(n['activo'])}</td>"
        for n in networks
    ]
    return table_html(["Red", "chain_id", "Explorador", "RPC", "Inicio", "Estado"], rows)


def render_token_table(tokens: list[dict[str, Any]]) -> str:
    """Tabla de tokens del catálogo, activos e inactivos."""
    if not tokens:
        return empty_state("No hay tokens en el catálogo.")
    rows = [
        f"<td>{_esc(t['chain_id'])}</td><td>{mono(t['contract_address'])}</td>"
        f"<td>{_esc(t['symbol'])}</td><td>{_esc(t['decimals'])}</td>"
        f"<td>{_esc(t['asset_code'])}</td><td>{_estado(t['activo'])}</td>"
        for t in tokens
    ]
    return table_html(
        ["chain_id", "Contrato", "Símbolo", "Decimales", "Código de activo", "Estado"], rows
    )


def render_probe(result: dict[str, Any]) -> str:
    """Resultado de la prueba del RPC: conectividad y coincidencia de chain_id."""
    prefijo = f"{result['name']}: "
    texto = prefijo + _sanear(str(result["message"]))
    if result["ok"] and result["matches"]:
        return status_banner(texto, "ok")
    if result["ok"]:
        return status_banner(texto, "warning")
    return status_banner(texto, "error")


def render_error(exc: Exception) -> str:
    """Error del cuaderno con el criterio común, sin URL, credenciales ni parámetros de fila."""
    return status_banner(f"Error: {_sanear(error_message(exc))}", "error")


def _network_options(networks: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    opciones: list[tuple[str, Any]] = [("Nueva red", NEW)]
    opciones += [(f"{n['name']} ({n['chain_id']})", n["chain_id"]) for n in networks]
    return opciones


def _token_key(token: dict[str, Any]) -> str:
    return f"{token['chain_id']}:{token['contract_address']}"


def _token_options(tokens: list[dict[str, Any]]) -> list[tuple[str, Any]]:
    opciones: list[tuple[str, Any]] = [("Nuevo token", NEW)]
    opciones += [(f"{t['asset_code']} · chain {t['chain_id']}", _token_key(t)) for t in tokens]
    return opciones


def _fila(*widgets_fila: widgets.Widget) -> widgets.HBox:
    return widgets.HBox(list(widgets_fila), layout=ACTION_LAYOUT)


def _boton(descripcion: str, kind: str = "neutral") -> widgets.Button:
    return widgets.Button(description=descripcion, style=button_style(kind))


def build_catalog(settings: Settings | None = None) -> widgets.VBox:
    """Construye el cuaderno del catálogo con las pestañas Redes y Tokens."""
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)
    out = widgets.HTML()

    def _catalogo(service: CatalogService) -> dict[str, list[dict[str, Any]]]:
        return service.list_catalog(include_inactive=True)

    def _ejecutar(accion: Callable[[CatalogService], str]) -> bool:
        """Abre una sesión, ejecuta la acción y confirma; muestra el error saneado si falla."""
        try:
            with Session(engine) as session:
                mensaje = accion(CatalogService(session))
                session.commit()
        except Exception as exc:
            out.value = render_error(exc)
            return False
        out.value = status_banner(mensaje, "ok")
        return True

    # Redes ----------------------------------------------------------------
    red_selector = widgets.Dropdown(options=[], layout=FIELD_LAYOUT, style=field_style())
    red_chain = widgets.IntText(description="chain_id", layout=FIELD_LAYOUT, style=field_style())
    red_name = widgets.Text(description="Nombre", layout=FIELD_LAYOUT, style=field_style())
    red_explorer = widgets.Text(description="Explorador", layout=FIELD_LAYOUT, style=field_style())
    red_rpc = widgets.Text(
        description="RPC",
        placeholder="Nueva URL RPC; vacío conserva la actual",
        layout=FIELD_LAYOUT,
        style=field_style(),
    )
    red_inicio = widgets.Text(
        description="Inicio",
        placeholder="AAAA-MM-DD (vacío = bloque 0)",
        layout=FIELD_LAYOUT,
        style=field_style(),
    )
    red_tabla = widgets.HTML()
    red_alta = _boton("Dar de alta", "primary")
    red_guardar = _boton("Guardar cambios")
    red_baja = _boton("Dar de baja", "deactivate")
    red_baja.add_class(BUTTON_CLASS_DEACTIVATE)
    red_confirmar = _boton("Confirmar baja", "deactivate")
    red_confirmar.add_class(BUTTON_CLASS_DEACTIVATE)
    red_confirmar.layout = CONFIRM_LAYOUT
    red_probar = _boton("Probar RPC")

    # Tokens ---------------------------------------------------------------
    token_selector = widgets.Dropdown(options=[], layout=FIELD_LAYOUT, style=field_style())
    token_red = widgets.Dropdown(options=[], layout=FIELD_LAYOUT, style=field_style())
    token_contrato = widgets.Text(description="Contrato", layout=FIELD_LAYOUT, style=field_style())
    token_symbol = widgets.Text(description="Símbolo", layout=FIELD_LAYOUT, style=field_style())
    token_decimals = widgets.IntText(
        description="Decimales", layout=FIELD_LAYOUT, style=field_style()
    )
    token_asset = widgets.Text(description="Código", layout=FIELD_LAYOUT, style=field_style())
    token_tabla = widgets.HTML()
    token_alta = _boton("Dar de alta", "primary")
    token_guardar = _boton("Guardar cambios")
    token_baja = _boton("Dar de baja", "deactivate")
    token_baja.add_class(BUTTON_CLASS_DEACTIVATE)
    token_confirmar = _boton("Confirmar baja", "deactivate")
    token_confirmar.add_class(BUTTON_CLASS_DEACTIVATE)
    token_confirmar.layout = CONFIRM_LAYOUT

    def _redes_y_tokens() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with Session(engine) as session:
            datos = _catalogo(CatalogService(session))
        return datos["networks"], datos["tokens"]

    def _reload(seleccion_red: Any = NEW, seleccion_token: Any = NEW) -> None:
        redes, tokens = _redes_y_tokens()
        red_tabla.value = render_network_table(redes)
        token_tabla.value = render_token_table(tokens)
        red_selector.options = _network_options(redes)
        red_selector.value = seleccion_red
        token_red.options = [(f"{n['name']} ({n['chain_id']})", n["chain_id"]) for n in redes]
        token_selector.options = _token_options(tokens)
        token_selector.value = seleccion_token
        _rellenar_red(red_selector.value, redes)
        _rellenar_token(token_selector.value, tokens)
        red_confirmar.layout.display = "none"
        token_confirmar.layout.display = "none"

    def _rellenar_red(valor: Any, redes: list[dict[str, Any]]) -> None:
        actual = next((n for n in redes if n["chain_id"] == valor), None)
        nueva = actual is None
        red_chain.value = 0 if nueva else actual["chain_id"]
        red_name.value = "" if nueva else actual["name"]
        red_explorer.value = "" if nueva else actual["explorer_url"]
        # La URL guardada puede llevar clave: no se envía al estado del widget del navegador.
        red_rpc.value = ""
        red_inicio.value = (
            ""
            if nueva or actual["sync_start_date"] is None
            else actual["sync_start_date"].isoformat()
        )
        red_chain.disabled = not nueva
        for campo in (red_name, red_explorer, red_rpc, red_inicio):
            campo.disabled = False
        red_guardar.disabled = nueva
        red_baja.disabled = nueva
        red_probar.disabled = nueva

    def _rellenar_token(valor: Any, tokens: list[dict[str, Any]]) -> None:
        actual = next((t for t in tokens if _token_key(t) == valor), None)
        nuevo = actual is None
        token_red.value = token_red.value if nuevo else actual["chain_id"]
        token_contrato.value = "" if nuevo else actual["contract_address"]
        token_symbol.value = "" if nuevo else actual["symbol"]
        token_decimals.value = 0 if nuevo else actual["decimals"]
        token_asset.value = "" if nuevo else actual["asset_code"]
        for campo in (token_red, token_contrato):
            campo.disabled = not nuevo
        token_alta.disabled = not nuevo and actual["activo"]
        token_guardar.disabled = nuevo or not actual["activo"]
        token_baja.disabled = nuevo or not actual["activo"]

    def _alta_red(_: Any) -> None:
        dato = NetworkCreate(
            chain_id=red_chain.value,
            name=red_name.value,
            explorer_url=red_explorer.value,
            rpc_url=red_rpc.value,
            sync_start_date=_parse_start_date(red_inicio.value),
        )

        def accion(servicio: CatalogService) -> str:
            creada = servicio.create_network(dato, reason="alta desde el cuaderno")
            return f"Red «{creada.name}» dada de alta."

        if _ejecutar(accion):
            _reload(red_chain.value, token_selector.value)

    def _guardar_red(_: Any) -> None:
        chain = red_selector.value
        cambios: dict[str, Any] = {
            "name": red_name.value,
            "explorer_url": red_explorer.value,
            "sync_start_date": _parse_start_date(red_inicio.value),
        }
        if red_rpc.value.strip():
            cambios["rpc_url"] = red_rpc.value

        def accion(servicio: CatalogService) -> str:
            servicio.update_network(chain, cambios, reason="edición desde el cuaderno")
            return f"Red {chain} actualizada."

        if _ejecutar(accion):
            _reload(chain, token_selector.value)

    def _baja_red(_: Any) -> None:
        red_confirmar.layout.display = ""
        out.value = status_banner(PENDING_DEACTIVATION, "warning")

    def _confirmar_baja_red(_: Any) -> None:
        chain = red_selector.value
        red_confirmar.layout.display = "none"

        def accion(servicio: CatalogService) -> str:
            servicio.deactivate_network(chain, reason="baja desde el cuaderno")
            return "Red dada de baja."

        if _ejecutar(accion):
            _reload(NEW, token_selector.value)

    def _probar(_: Any) -> None:
        chain = red_selector.value
        try:
            with Session(engine) as session:
                resultado = CatalogService(session).probe_network(chain)
        except Exception as exc:
            out.value = render_error(exc)
            return
        out.value = render_probe(resultado)

    def _cambios_token() -> dict[str, Any]:
        return {
            "symbol": token_symbol.value,
            "decimals": token_decimals.value,
            "asset_code": token_asset.value,
        }

    def _alta_token(_: Any) -> None:
        """Crea el token si no existe; si ya existe dado de baja, lo da de alta de nuevo."""
        chain = token_red.value
        contrato = token_contrato.value
        cambios = _cambios_token()
        existente = next(
            (
                t
                for t in _redes_y_tokens()[1]
                if t["chain_id"] == chain
                and t["contract_address"].lower() == str(contrato).strip().lower()
            ),
            None,
        )
        if existente is not None:

            def accion(servicio: CatalogService) -> str:
                servicio.reactivate_token(
                    chain,
                    existente["contract_address"],
                    cambios,
                    reason="alta de nuevo desde el cuaderno",
                )
                return f"Token «{cambios['asset_code']}» dado de alta de nuevo."

            destino = _token_key(existente)
        else:
            dato = TokenCreate(
                chain_id=chain,
                contract_address=contrato,
                symbol=cambios["symbol"],
                decimals=cambios["decimals"],
                asset_code=cambios["asset_code"],
            )

            def accion(servicio: CatalogService) -> str:
                creado = servicio.create_token(dato, reason="alta desde el cuaderno")
                return f"Token «{creado.asset_code}» dado de alta."

            destino = NEW

        if _ejecutar(accion):
            _reload(red_selector.value, destino)

    def _guardar_token(_: Any) -> None:
        chain, contrato = _token_chain_address(token_selector.value)
        cambios = _cambios_token()

        def accion(servicio: CatalogService) -> str:
            servicio.update_token(chain, contrato, cambios, reason="edición desde el cuaderno")
            return "Token actualizado."

        if _ejecutar(accion):
            _reload(red_selector.value, token_selector.value)

    def _baja_token(_: Any) -> None:
        token_confirmar.layout.display = ""
        out.value = status_banner(PENDING_DEACTIVATION, "warning")

    def _confirmar_baja_token(_: Any) -> None:
        chain, contrato = _token_chain_address(token_selector.value)
        token_confirmar.layout.display = "none"

        def accion(servicio: CatalogService) -> str:
            servicio.deactivate_token(chain, contrato, reason="baja desde el cuaderno")
            return "Token dado de baja."

        if _ejecutar(accion):
            _reload(red_selector.value, NEW)

    def _token_chain_address(valor: str) -> tuple[int, str]:
        chain, _, contrato = str(valor).partition(":")
        return int(chain), contrato

    def _al_cambiar_red(change: dict[str, Any]) -> None:
        if change["name"] == "value":
            out.value = ""
            _rellenar_red(change["new"], _redes_y_tokens()[0])

    def _al_cambiar_token(change: dict[str, Any]) -> None:
        if change["name"] == "value":
            out.value = ""
            _rellenar_token(change["new"], _redes_y_tokens()[1])

    red_selector.observe(_al_cambiar_red, names="value")
    token_selector.observe(_al_cambiar_token, names="value")
    red_alta.on_click(_alta_red)
    red_guardar.on_click(_guardar_red)
    red_baja.on_click(_baja_red)
    red_confirmar.on_click(_confirmar_baja_red)
    red_probar.on_click(_probar)
    token_alta.on_click(_alta_token)
    token_guardar.on_click(_guardar_token)
    token_baja.on_click(_baja_token)
    token_confirmar.on_click(_confirmar_baja_token)

    red_form = widgets.VBox(
        [
            red_selector,
            red_chain,
            red_name,
            red_explorer,
            red_rpc,
            red_inicio,
            _fila(red_alta, red_guardar, red_baja, red_confirmar, red_probar),
        ],
        layout={"padding": "0", "width": "100%"},
    )
    token_form = widgets.VBox(
        [
            token_selector,
            token_red,
            token_contrato,
            token_symbol,
            token_decimals,
            token_asset,
            _fila(token_alta, token_guardar, token_baja, token_confirmar),
        ],
        layout={"padding": "0", "width": "100%"},
    )
    pestanas = widgets.Tab(
        children=[
            widgets.VBox([red_tabla, red_form]),
            widgets.VBox([token_tabla, token_form]),
        ]
    )
    pestanas.set_title(0, "Redes")
    pestanas.set_title(1, "Tokens")

    _reload()
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Catálogo de redes y tokens",
                    "Alta, edición y baja de redes y tokens. La prueba del RPC solo lee.",
                )
            ),
            pestanas,
            out,
        ],
        layout={"padding": "8px"},
    )


def show_catalog(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el cuaderno del catálogo; Jupyter lo muestra como resultado de la celda."""
    return build_catalog(settings)
