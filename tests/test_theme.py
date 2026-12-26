"""Pruebas del sistema visual compartido de los cuadernos (``ui/theme.py``)."""

from __future__ import annotations

import subprocess
import sys

from crypto_manager.ui import theme


def test_paleta_define_los_colores_una_vez() -> None:
    """Escenario 5: los colores base están en PALETTE y el CSS los usa como variables."""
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
    """Escenario 6: los helpers se importan desde theme y funcionan sin usar el cuaderno."""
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
    """CB-02: alias o mensaje con HTML se escapan en tabla, banner, tarjeta y distintivos."""
    malo = "<script>x</script>"
    assert "<script>" not in theme.header(malo, malo)
    assert "<script>" not in theme.section_card(malo, malo.replace("<", "&lt;"))
    assert "<script>" not in theme.badge(malo)
    assert "<script>" not in theme.mono(malo)
    assert "<script>" not in theme.status_banner(malo, "error")
    assert "<script>" not in theme.empty_state(malo)
    assert "<script>" not in theme.table_html([malo], [])
