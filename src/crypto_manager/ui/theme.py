"""Sistema visual compartido de los cuadernos: paleta, estilos CSS y helpers de presentación.

Estilo claro con tarjetas: fondo blanco, bordes gris claro, acento azul sobrio, avisos verde,
ámbar y rojo, y monoespaciada para direcciones y contratos. El CSS se inyecta desde Python con
``style_tag``, porque ``ipywidgets.Layout`` no expone fondo ni radio de borde, y así cada
cuaderno conserva una única celda de arranque.

Este módulo no tiene lógica de negocio ni importa modelos, RPC, banca ni Web3. Todo valor que
recibe pasa por ``html.escape``, salvo ``table_html``, que espera celdas ya escapadas.
"""

from __future__ import annotations

import html

import ipywidgets as widgets

PALETTE: dict[str, str] = {
    "background": "#ffffff",
    "border": "#d0d7de",
    "accent": "#1f6feb",
    "ok": "#1a7f37",
    "warning": "#9a6700",
    "error": "#b42318",
    "text": "#1f2328",
    "muted": "#57606a",
    "row_alt": "#f6f8fa",
    "primary_bg": "#ddf4ff",
    "primary_text": "#0969da",
    "neutral_bg": "#f6f8fa",
    "badge_network": "#ddf4ff",
    "badge_token": "#fbefff",
    "badge_inactive": "#eaeef2",
    "deactivate_bg": "#fff1f0",
    "deactivate_border": "#f5c2bd",
    "selected_bg": "#cfe6ff",
}

_MONO_FAMILY = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
_SANS_FAMILY = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif"

CSS = f"""
:root {{
  --cm-background: {PALETTE["background"]};
  --cm-border: {PALETTE["border"]};
  --cm-accent: {PALETTE["accent"]};
  --cm-ok: {PALETTE["ok"]};
  --cm-warning: {PALETTE["warning"]};
  --cm-error: {PALETTE["error"]};
  --cm-text: {PALETTE["text"]};
  --cm-muted: {PALETTE["muted"]};
  --cm-row-alt: {PALETTE["row_alt"]};
  --cm-deactivate-bg: {PALETTE["deactivate_bg"]};
  --cm-deactivate-border: {PALETTE["deactivate_border"]};
  --cm-selected-bg: {PALETTE["selected_bg"]};
}}
.cm-root {{
  font-family: {_SANS_FAMILY};
  color: var(--cm-text);
  background: var(--cm-background);
}}
.cm-header {{
  border-bottom: 2px solid var(--cm-accent);
  padding: 8px 0 6px 0;
  margin-bottom: 12px;
}}
.cm-header h3 {{
  margin: 0;
  color: var(--cm-text);
}}
.cm-header p {{
  margin: 4px 0 0 0;
  color: var(--cm-muted);
}}
.cm-card {{
  box-sizing: border-box;
  max-width: 100%;
  min-width: 0;
  background: var(--cm-background);
  border: 1px solid var(--cm-border);
  border-radius: 8px;
  padding: 12px 16px;
  margin: 0 0 12px 0;
}}
.cm-card .widget-text, .cm-card .widget-dropdown, .cm-card .widget-select-multiple, .cm-card .widget-hbox {{
  max-width: 100%;
  box-sizing: border-box;
}}
.cm-card input, .cm-card select, .cm-card textarea {{
  box-sizing: border-box;
  min-width: 0;
  max-width: 100%;
}}
.cm-row {{
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 0;
  border-bottom: 1px solid var(--cm-border);
}}
.cm-row-head {{
  font-weight: 600;
  color: var(--cm-muted);
}}
.cm-list-head {{
  margin-top: 16px;
}}
.cm-row .cm-cell {{
  padding: 0 6px;
}}
.cm-cell {{
  min-width: 0;
  overflow-wrap: anywhere;
}}
.cm-cell-center {{
  text-align: center;
  display: flex;
  justify-content: center;
  align-items: center;
}}
.cm-card-title {{
  font-weight: 600;
  font-size: 1.05em;
  margin-bottom: 8px;
  color: var(--cm-text);
}}
.cm-detail {{
  display: grid;
  grid-template-columns: max-content minmax(0, 1fr);
  gap: 6px 16px;
  align-items: baseline;
}}
.cm-detail-label {{
  color: var(--cm-muted);
}}
.cm-detail-value {{
  min-width: 0;
  overflow-wrap: anywhere;
}}
.cm-detail-amount {{
  font-family: {_MONO_FAMILY};
}}
/* La alineación se declara con dos clases sobre el mismo elemento, como .cm-toggle.cm-toggle:
   gana por especificidad a una regla antigua de una sola clase que persista en el kernel,
   con independencia del orden de las reglas. Ningún selector alinea el importe a la derecha. */
.cm-detail-value.cm-detail-amount {{
  text-align: left;
}}
.cm-table {{
  border-collapse: collapse;
  width: 100%;
}}
.cm-table th {{
  text-align: left;
  color: var(--cm-muted);
  font-weight: 600;
  border-bottom: 1px solid var(--cm-border);
  padding: 6px 8px;
}}
.cm-table td {{
  border-bottom: 1px solid var(--cm-border);
  padding: 6px 8px;
  vertical-align: top;
}}
.cm-row-alt {{
  background: var(--cm-row-alt);
}}
.cm-badge, .cm-badge-token, .cm-badge-inactive {{
  display: inline-block;
  border-radius: 12px;
  padding: 1px 8px;
  margin-right: 4px;
  font-size: 0.9em;
  color: var(--cm-text);
  border: 1px solid var(--cm-border);
}}
.cm-badge {{
  background: {PALETTE["badge_network"]};
}}
.cm-badge-token {{
  background: {PALETTE["badge_token"]};
}}
.cm-badge-inactive {{
  background: {PALETTE["badge_inactive"]};
  color: {PALETTE["muted"]};
}}
.cm-banner-ok, .cm-banner-error, .cm-banner-warning {{
  border-radius: 6px;
  padding: 8px 12px;
  margin: 8px 0;
  border-left: 4px solid;
}}
.cm-banner-ok {{
  border-color: var(--cm-ok);
  color: var(--cm-ok);
  background: #f0fff4;
}}
.cm-banner-error {{
  border-color: var(--cm-error);
  color: var(--cm-error);
  background: #fff5f5;
}}
.cm-banner-warning {{
  border-color: var(--cm-warning);
  color: var(--cm-warning);
  background: #fffbea;
}}
.cm-empty {{
  color: var(--cm-muted);
  font-style: italic;
  padding: 8px 0;
}}
.cm-mono {{
  font-family: {_MONO_FAMILY};
  font-size: 0.92em;
}}
.cm-btn-deactivate, .cm-btn-deactivate button {{
  color: var(--cm-error);
  border: 1px solid var(--cm-deactivate-border);
  font-weight: 600;
}}
.cm-address-link, .cm-address-link button {{
  background: transparent;
  border: none;
  box-shadow: none;
  color: var(--cm-accent);
  cursor: pointer;
  font-family: {_MONO_FAMILY};
  font-size: 0.92em;
  padding: 0;
  text-align: left;
  text-decoration: underline;
}}
.cm-join {{
  display: inline-flex;
  flex-wrap: nowrap;
  align-items: stretch;
  gap: 0;
  width: auto;
}}
.cm-join .cm-join-item {{
  background: {PALETTE["background"]};
  border: 1px solid var(--cm-border);
  border-radius: 0;
  box-shadow: none;
  color: var(--cm-text);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 0.9em;
  margin: 0 0 0 -1px;
  min-width: 36px;
  padding: 4px 10px;
  text-align: center;
}}
.cm-join .cm-join-item:first-child {{
  border-radius: 6px 0 0 6px;
  margin-left: 0;
}}
.cm-join .cm-join-item:last-child {{
  border-radius: 0 6px 6px 0;
}}
.cm-join .cm-join-item:hover:not(:disabled) {{
  background: {PALETTE["neutral_bg"]};
}}
.cm-join .cm-join-item:disabled {{
  color: {PALETTE["muted"]};
  cursor: not-allowed;
  opacity: 0.5;
}}
.cm-join .cm-join-item.cm-join-active {{
  background: var(--cm-accent);
  border-color: var(--cm-accent);
  color: {PALETTE["background"]};
  font-weight: 600;
  z-index: 1;
}}
.cm-toggle.cm-toggle {{
  background: {PALETTE["neutral_bg"]};
  border: 1px solid var(--cm-border);
  color: {PALETTE["muted"]};
  font-weight: 600;
}}
.cm-toggle.cm-toggle-on {{
  background: {PALETTE["selected_bg"]};
  color: {PALETTE["primary_text"]};
}}
.cm-filter-group {{
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--cm-background);
  border: 1px solid var(--cm-border);
  border-radius: 8px;
  padding: 8px 10px;
  margin: 0 0 8px 0;
}}
.cm-filter-row {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}
.cm-filter-field {{
  box-sizing: border-box;
  min-height: 30px;
}}
.cm-filter-field input, .cm-filter-field select {{
  box-sizing: border-box;
  background: var(--cm-background);
  border: 1px solid var(--cm-border);
  border-radius: 6px;
  color: var(--cm-text);
  height: 30px;
}}
.cm-row-selected {{
  background: var(--cm-selected-bg);
}}
"""

_BANNER_CLASSES = {"ok": "cm-banner-ok", "error": "cm-banner-error", "warning": "cm-banner-warning"}
_BADGE_CLASSES = {
    "network": "cm-badge",
    "token": "cm-badge-token",
    "inactive": "cm-badge-inactive",
}
_BUTTON_COLORS = {
    "primary": PALETTE["primary_bg"],
    "neutral": PALETTE["neutral_bg"],
    "deactivate": PALETTE["deactivate_bg"],
    "danger": PALETTE["error"],
    "selected": PALETTE["selected_bg"],
}
_BUTTON_TEXT_COLORS = {
    "primary": PALETTE["primary_text"],
    "neutral": PALETTE["muted"],
    "deactivate": PALETTE["error"],
    "danger": "#ffffff",
    "selected": PALETTE["primary_text"],
}

BUTTON_CLASS_DEACTIVATE = "cm-btn-deactivate"
# Acción de copiar: texto subrayado clicable, sin fondo ni borde (mismo patrón que las direcciones).
LINK_CLASS = "cm-address-link"
# Paginación al estilo DaisyUI: grupo unido (join), elemento del grupo y página activa.
JOIN_CLASS = "cm-join"
JOIN_ITEM_CLASS = "cm-join-item"
JOIN_ACTIVE_CLASS = "cm-join-active"
# Clases de los botones de alternancia: ``ToggleButton`` no admite fondo propio en su estilo.
TOGGLE_CLASS = "cm-toggle"
TOGGLE_ON_CLASS = "cm-toggle-on"
# Grupos de filtros al estilo DaisyUI ``filter``: contenedor del grupo, fila alineada y campo
# (``Dropdown`` o ``Text``) con altura, borde y radio comunes del tema.
FILTER_GROUP_CLASS = "cm-filter-group"
FILTER_ROW_CLASS = "cm-filter-row"
FILTER_FIELD_CLASS = "cm-filter-field"
# Fila de lista seleccionada: fondo de selección del tema, sin estilos sueltos del explorador.
ROW_SELECTED_CLASS = "cm-row-selected"
# El relleno de la tarjeta suma 16 px a cada lado: el campo deja ese margen para no desbordar.
FIELD_WIDTH = "calc(100% - 32px)"
FIELD_LAYOUT = widgets.Layout(width=FIELD_WIDTH, max_width=FIELD_WIDTH)
BUTTON_LAYOUT = widgets.Layout(width="auto", min_width="140px", margin="0 12px 8px 0")
CONFIRM_LAYOUT = widgets.Layout(
    display="none", width="auto", min_width="140px", margin="0 12px 8px 0"
)
ACTION_LAYOUT = widgets.Layout(
    width="100%",
    flex_flow="row wrap",
    justify_content="flex-start",
    align_items="center",
    padding="8px 0 0 0",
)
CELL_LAYOUT = widgets.Layout(flex="1 1 0", min_width="0")
# Botones de alternancia de redes y tokens: ajustan en filas y dejan la etiqueta a 110 px.
TOGGLE_LAYOUT = widgets.Layout(width="auto", min_width="90px", margin="0 8px 8px 0")
LABEL_LAYOUT = widgets.Layout(width="110px", min_width="110px", padding="6px 0")
TOGGLE_ROW_LAYOUT = widgets.Layout(
    width="calc(100% - 110px)", flex_flow="row wrap", align_items="center"
)


def field_style() -> dict[str, str]:
    """Estilo de campo con ancho común de etiqueta; devuelve un diccionario nuevo en cada llamada."""
    return {"description_width": "110px"}


def style_tag() -> widgets.HTML:
    """Bloque ``<style>`` con el CSS del tema; debe ser el primer hijo del cuaderno."""
    return widgets.HTML(value=f"<style>{CSS}</style>")


def header(title: str, subtitle: str = "") -> str:
    """Cabecera de sección con título y subtítulo opcional, ambos escapados."""
    sub = f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    return f'<div class="cm-header"><h3>{html.escape(title)}</h3>{sub}</div>'


def section_card(title: str, body_html: str) -> str:
    """Tarjeta con título escapado y contenido HTML que ya viene escapado por el llamador."""
    return (
        f'<div class="cm-card"><div class="cm-card-title">{html.escape(title)}</div>'
        f"{body_html}</div>"
    )


def table_html(headers: list[str], rows_html: list[str]) -> str:
    """Tabla con cabeceras escapadas y filas alternas; cada fila ya viene escapada."""
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join(
        f'<tr class="cm-row-alt">{row}</tr>' if index % 2 else f"<tr>{row}</tr>"
        for index, row in enumerate(rows_html)
    )
    return f'<table class="cm-table"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def badge(text: str, kind: str = "network") -> str:
    """Distintivo de red, token o estado inactivo; el texto se escapa."""
    if kind not in _BADGE_CLASSES:
        raise ValueError(f"Tipo de distintivo no soportado: {kind}")
    return f'<span class="{_BADGE_CLASSES[kind]}">{html.escape(text)}</span>'


def mono(text: str) -> str:
    """Texto monoespaciado para direcciones y contratos; se escapa."""
    return f'<span class="cm-mono">{html.escape(text)}</span>'


def status_banner(message: str, kind: str) -> str:
    """Banner de estado: ``ok``, ``error`` o ``warning``; el mensaje se escapa."""
    if kind not in _BANNER_CLASSES:
        raise ValueError(f"Tipo de aviso no soportado: {kind}")
    return f'<div class="{_BANNER_CLASSES[kind]}">{html.escape(message)}</div>'


def empty_state(message: str) -> str:
    """Estado vacío con un mensaje escapado."""
    return f'<div class="cm-empty">{html.escape(message)}</div>'


def button_style(kind: str = "neutral") -> widgets.ButtonStyle:
    """Estilo de botón: ``primary``, ``danger``, ``neutral``, ``deactivate`` o ``selected``."""
    if kind not in _BUTTON_COLORS:
        raise ValueError(f"Tipo de botón no soportado: {kind}")
    return widgets.ButtonStyle(
        button_color=_BUTTON_COLORS[kind],
        text_color=_BUTTON_TEXT_COLORS[kind],
        font_weight="600",
    )


__all__ = [
    "BUTTON_CLASS_DEACTIVATE",
    "ACTION_LAYOUT",
    "BUTTON_LAYOUT",
    "CELL_LAYOUT",
    "CONFIRM_LAYOUT",
    "CSS",
    "FILTER_FIELD_CLASS",
    "FILTER_GROUP_CLASS",
    "FILTER_ROW_CLASS",
    "FIELD_LAYOUT",
    "FIELD_WIDTH",
    "JOIN_ACTIVE_CLASS",
    "JOIN_CLASS",
    "JOIN_ITEM_CLASS",
    "LABEL_LAYOUT",
    "LINK_CLASS",
    "TOGGLE_LAYOUT",
    "TOGGLE_CLASS",
    "TOGGLE_ON_CLASS",
    "TOGGLE_ROW_LAYOUT",
    "PALETTE",
    "ROW_SELECTED_CLASS",
    "badge",
    "button_style",
    "empty_state",
    "field_style",
    "header",
    "mono",
    "section_card",
    "status_banner",
    "style_tag",
    "table_html",
]
