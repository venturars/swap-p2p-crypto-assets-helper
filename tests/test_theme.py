"""Pruebas del sistema visual compartido de los cuadernos (``ui/theme.py``)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from crypto_manager.ui import theme


def test_paleta_define_los_colores_una_vez() -> None:
    """Los colores base están en PALETTE y el CSS los usa como variables."""
    esperados = {
        "background": "#ffffff",
        "border": "#d0d7de",
        "accent": "#1f6feb",
        "ok": "#1a7f37",
        "warning": "#9a6700",
        "error": "#b42318",
    }
    for clave, color in esperados.items():
        assert theme.PALETTE[clave] == color
        assert f"--cm-{clave}: {color};" in theme.CSS
    assert theme.CSS.count("#1f6feb") == 1


def test_helpers_funcionan_sin_wallet_registry() -> None:
    """Los helpers se importan desde theme y funcionan sin usar el cuaderno."""
    codigo = (
        "from crypto_manager.ui.theme import style_tag, header, section_card, "
        "table_html, badge, status_banner\n"
        "assert style_tag().value.startswith('<style>')\n"
        "assert 'cm-table' in table_html(['A'], ['<td>1</td>'])\n"
        "assert 'cm-badge' in badge('Base')\n"
        "assert 'cm-banner-ok' in status_banner('ok', 'ok')\n"
        "assert 'cm-card' in section_card('T', '')\n"
        "assert 'cm-header' in header('T')\n"
    )
    resultado = subprocess.run(
        [sys.executable, "-c", codigo], capture_output=True, text=True, check=False
    )
    assert resultado.returncode == 0, resultado.stderr


def test_helpers_escapan_valores() -> None:
    """Alias o mensaje con HTML se escapan en tabla, banner, tarjeta y distintivos."""
    malo = "<script>x</script>"
    assert "<script>" not in theme.header(malo, malo)
    assert "<script>" not in theme.section_card(malo, malo.replace("<", "&lt;"))
    assert "<script>" not in theme.badge(malo)
    assert "<script>" not in theme.mono(malo)
    assert "<script>" not in theme.status_banner(malo, "error")
    assert "<script>" not in theme.empty_state(malo)
    assert "<script>" not in theme.table_html([malo], [])


def test_paleta_de_baja_y_css_sin_desbordamiento() -> None:
    """El botón de baja tiene paleta propia y la tarjeta no suma ancho con el padding."""
    assert theme.PALETTE["deactivate_bg"] == "#fff1f0"
    assert theme.PALETTE["deactivate_border"] == "#f5c2bd"
    assert "--cm-deactivate-bg: #fff1f0;" in theme.CSS
    assert "--cm-deactivate-border: #f5c2bd;" in theme.CSS

    tarjeta = theme.CSS.split(".cm-card {", 1)[1].split("}", 1)[0]
    assert "box-sizing: border-box;" in tarjeta
    assert "max-width: 100%;" in tarjeta
    assert ".cm-card .widget-text" in theme.CSS
    assert ".cm-btn-deactivate button" in theme.CSS
    assert "color: var(--cm-error);" in theme.CSS
    assert "text-overflow" not in theme.CSS
    assert "ellipsis" not in theme.CSS


def test_estilo_de_baja_y_layouts_compartidos() -> None:
    """«Dar de baja» se distingue de los otros botones y los campos comparten ancho de etiqueta."""
    estilo = theme.button_style("deactivate")
    assert estilo.button_color == theme.PALETTE["deactivate_bg"] == "#fff1f0"
    assert estilo.text_color == theme.PALETTE["error"] == "#b42318"
    assert estilo.font_weight == "600"
    primario = theme.button_style("primary")
    assert primario.button_color == theme.PALETTE["primary_bg"] == "#ddf4ff"
    assert primario.text_color == theme.PALETTE["primary_text"] == "#0969da"
    assert primario.font_weight == "600"
    peligro = theme.button_style("danger")
    assert peligro.button_color == theme.PALETTE["error"] == "#b42318"
    assert peligro.text_color == "#ffffff"
    assert peligro.font_weight == "600"
    neutral = theme.button_style("neutral")
    assert neutral.button_color == theme.PALETTE["neutral_bg"] == "#f6f8fa"
    assert neutral.text_color == theme.PALETTE["muted"] == "#57606a"
    assert neutral.font_weight == "600"
    assert theme.BUTTON_CLASS_DEACTIVATE == "cm-btn-deactivate"
    assert theme.BUTTON_LAYOUT.width == "auto"
    assert theme.BUTTON_LAYOUT.min_width == "140px"
    assert theme.BUTTON_LAYOUT.margin == "0 12px 8px 0"
    assert theme.CONFIRM_LAYOUT.display == "none"
    assert theme.CONFIRM_LAYOUT.min_width == "140px"
    assert theme.CONFIRM_LAYOUT.margin == "0 12px 8px 0"
    assert theme.FIELD_WIDTH == "calc(100% - 32px)"
    assert theme.FIELD_LAYOUT.width == theme.FIELD_LAYOUT.max_width == "calc(100% - 32px)"
    assert theme.ACTION_LAYOUT.flex_flow == "row wrap"
    assert theme.ACTION_LAYOUT.justify_content == "flex-start"
    assert theme.ACTION_LAYOUT.padding == "8px 0 0 0"
    assert theme.CELL_LAYOUT.min_width == "0"
    assert theme.field_style() == {"description_width": "110px"}
    assert theme.field_style() is not theme.field_style()
    with pytest.raises(ValueError, match="Tipo de botón no soportado"):
        theme.button_style("inexistente")


def test_listas_de_seleccion_y_enlace_de_direccion() -> None:
    """Las listas de selección y la fila elegida comparten el tema; la dirección es copiable."""
    seleccionado = theme.button_style("selected")
    assert seleccionado.button_color == theme.PALETTE["selected_bg"] == "#cfe6ff"
    assert seleccionado.font_weight == "600"
    with pytest.raises(ValueError, match="Tipo de botón no soportado"):
        theme.button_style("inexistente-del-todo")

    assert theme.SELECTION_LIST_CLASS == "cm-selection-list"
    assert theme.ROW_SELECTED_CLASS == "cm-row-selected"
    assert theme.LABEL_LAYOUT.width == "110px"
    assert theme.SELECTION_LIST_LAYOUT.width == "calc(100% - 110px)"
    lista = theme.CSS.split(".cm-selection-list {", 1)[1].split("}", 1)[0]
    assert "background: var(--cm-background);" in lista
    assert "border: 1px solid var(--cm-border);" in lista
    assert "border-radius: 6px;" in lista
    assert "max-height: 180px;" in lista
    assert "overflow-y: auto;" in lista

    enlace = theme.CSS.split(".cm-address-link, .cm-address-link button {", 1)[1].split("}", 1)[0]
    assert "background: transparent;" in enlace
    assert "border: none;" in enlace
    assert "cursor: pointer;" in enlace
    assert "color: var(--cm-accent);" in enlace
    assert "text-decoration: underline;" in enlace
    assert "ui-monospace" in enlace


def test_regla_del_importe_supera_css_antiguo() -> None:
    """La alineación del importe usa dos clases: gana a una regla antigua de una sola clase."""
    alineacion = theme.CSS.split(".cm-detail-value.cm-detail-amount {", 1)[1].split("}", 1)[0]
    assert "text-align: left;" in alineacion

    fuente = theme.CSS.split("\n.cm-detail-amount {", 1)[1].split("}", 1)[0]
    assert "font-family" in fuente
    assert "text-align" not in fuente

    assert "text-align: right" not in theme.CSS
