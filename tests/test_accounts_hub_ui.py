"""Cuaderno ``accounts_hub``: capas, exportación, presentación y cuaderno (escenario 12).

La presentación se prueba con las funciones ``render_*`` y con el árbol de widgets de
``build_accounts_hub``, como hacen los demás cuadernos. No hay navegador. Los servicios leen la
base de prueba y ninguna prueba sale a la red.
"""

from __future__ import annotations

import ast
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from link_helpers import bloquear_red  # noqa: F401 - fixture autouse

from crypto_manager.config.settings import Settings
from crypto_manager.operations.errors import DomainError
from crypto_manager.ui import accounts_hub, show_accounts_hub
from crypto_manager.ui.accounts_hub import (
    build_accounts_hub,
    render_balances,
    render_error,
    render_link_legs,
    render_links,
    render_periods,
)

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/crypto_manager/ui"
PROHIBIDOS = {"models", "banking", "blockchain", "web3"}


def _importados(ruta: Path) -> set[str]:
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    nombres: set[str] = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.ImportFrom) and nodo.module:
            nombres.add(nodo.module)
        elif isinstance(nodo, ast.Import):
            nombres.update(alias.name for alias in nodo.names)
    return nombres


def _por_capa(nombres: set[str]) -> set[str]:
    """Segundo segmento de cada import ``crypto_manager.<capa>...`` o la raíz externa."""
    capas: set[str] = set()
    for nombre in nombres:
        partes = nombre.split(".")
        if partes[0] == "crypto_manager" and len(partes) > 1:
            capas.add(partes[1])
        else:
            capas.add(partes[0])
    return capas


def _recorrer(raiz: widgets.Widget):
    yield raiz
    for hijo in getattr(raiz, "children", ()) or ():
        yield from _recorrer(hijo)


def _html(raiz: widgets.Widget) -> str:
    return "".join(
        w.value for w in _recorrer(raiz) if isinstance(w, widgets.HTML) and isinstance(w.value, str)
    )


def test_cuaderno_no_importa_capas_prohibidas() -> None:
    """Escenario 12 y RNF-02: la UI no importa models, banking, blockchain ni web3."""
    capas = _por_capa(_importados(UI / "accounts_hub.py"))

    assert PROHIBIDOS.isdisjoint(capas)
    assert "operations" in capas and "accounting" in capas


def test_show_accounts_hub_esta_exportado_y_el_cuaderno_lo_llama() -> None:
    from crypto_manager import ui

    assert "show_accounts_hub" in ui.__all__
    assert ui.show_accounts_hub is show_accounts_hub

    notebook = json.loads((UI / "accounts_hub.ipynb").read_text(encoding="utf-8"))
    fuentes = ["".join(c["source"]) for c in notebook["cells"] if c["cell_type"] == "code"]
    con_contenido = [f for f in fuentes if f.strip()]
    assert len(con_contenido) == 1
    assert "from crypto_manager.ui import show_accounts_hub" in con_contenido[0]
    assert "show_accounts_hub()" in con_contenido[0]


def test_build_muestra_el_cuaderno_con_su_estructura(settings: Settings) -> None:
    raiz = build_accounts_hub(settings)

    assert isinstance(raiz, widgets.VBox)
    botones = [w.description for w in _recorrer(raiz) if isinstance(w, widgets.Button)]
    assert "Guardar enlace" in botones
    assert "Dar de baja" in botones
    assert "Aplicar filtros" in botones
    assert any(
        isinstance(w, widgets.Checkbox) and w.description == "Confirmo la baja"
        for w in _recorrer(raiz)
    )


def test_render_balances_avisa_sin_tipo_y_sin_valor() -> None:
    resumen = {
        "eur_bank": Decimal("1200.00"),
        "eur_cash": Decimal("300.00"),
        "wallets": [
            {
                "id": 1,
                "label": "Cartera 1",
                "alias": "Cartera 1",
                "display_address": "0x0001…",
                "eur_total": Decimal("0.00"),
                "pending_tokens": 1,
                "complete": False,
            },
        ],
        "fx": None,
        "eur_total": Decimal("1500.00"),
        "eur_total_complete": False,
    }

    html = render_balances(resumen)

    assert "1200.00" in html and "300.00" in html
    assert "Wallet · Cartera 1" in html
    assert "incompleta: 1 token sin valor EUR" in html
    assert "Sin tipo EUR/USD vigente" in html
    assert "sin valor" in html
    assert "Hay wallets con tokens sin valor EUR" in html


def _fila_cartera(
    label: str, *, pending: int = 0, total: str = "0.00", alias: str = "x"
) -> dict[str, Any]:
    return {
        "id": 1,
        "label": label,
        "alias": alias,
        "display_address": "0x1234567890abcdef",
        "eur_total": Decimal(total),
        "pending_tokens": pending,
        "complete": pending == 0,
    }


def _resumen_saldos(wallets: list[dict[str, Any]], *, completo: bool = True) -> dict[str, Any]:
    return {
        "eur_bank": Decimal("100.00"),
        "eur_cash": Decimal("20.00"),
        "wallets": wallets,
        "fx": {
            "rate": Decimal("1.08"),
            "date": date(2026, 6, 10),
            "source": "frankfurter",
            "provider": "ecb",
        },
        "eur_total": Decimal("212.59"),
        "eur_total_complete": completo,
    }


def test_render_balances_una_fila_por_cartera_sin_red_ni_token() -> None:
    """RF-14 y RF-17: banco, efectivo, una fila por cartera y el total; sin desglose."""
    resumen = _resumen_saldos(
        [
            _fila_cartera("Ana", total="92.59"),
            _fila_cartera("0x1234…cdef", total="46.30"),
        ]
    )

    html = render_balances(resumen)

    assert html.count("Wallet · ") == 2
    assert html.count("Banco EUR") == 1
    assert html.count("Efectivo EUR") == 1
    assert html.count("Total EUR:") == 1
    assert "212.59" in html and "92.59" in html and "46.30" in html
    texto = html.lower()
    assert "usdc" not in texto and "polygon" not in texto and "base" not in texto


def test_render_balances_etiqueta_alias_o_direccion_abreviada() -> None:
    """RF-15: la fila muestra el alias, o la dirección abreviada si no hay alias."""
    html = render_balances(_resumen_saldos([_fila_cartera("Ana"), _fila_cartera("0x1234…cdef")]))

    assert "Wallet · Ana" in html
    assert "Wallet · 0x1234…cdef" in html
    assert "0x1234567890abcdef" not in html


def test_render_balances_escapa_el_alias() -> None:
    html = render_balances(_resumen_saldos([_fila_cartera("<i>Ana</i>")]))

    assert "&lt;i&gt;Ana&lt;/i&gt;" in html
    assert "<i>Ana</i>" not in html


def test_render_balances_cuenta_tokens_pendientes_en_singular_y_plural() -> None:
    """RF-16: la cartera incompleta indica el número de tokens sin valor; sin importe inventado."""
    una = render_balances(_resumen_saldos([_fila_cartera("Ana", pending=1)], completo=False))
    dos = render_balances(_resumen_saldos([_fila_cartera("Ana", pending=2)], completo=False))
    completa = render_balances(_resumen_saldos([_fila_cartera("Ana")]))

    assert "incompleta: 1 token sin valor EUR" in una
    assert "incompleta: 2 tokens sin valor EUR" in dos
    assert "incompleta" not in completa


def test_render_balances_avisa_solo_si_el_total_no_esta_completo() -> None:
    """RF-17: el aviso de total incompleto aparece solo si alguna cartera lo es."""
    incompleto = render_balances(_resumen_saldos([_fila_cartera("Ana", pending=1)], completo=False))
    completo = render_balances(_resumen_saldos([_fila_cartera("Ana")], completo=True))

    assert "Hay wallets con tokens sin valor EUR" in incompleto
    assert "Hay wallets con tokens sin valor EUR" not in completo
    assert "Total EUR:</strong> 212.59" in completo


def test_render_balances_muestra_tipo_y_fecha_aplicados() -> None:
    resumen = {
        "eur_bank": Decimal("0.00"),
        "eur_cash": Decimal("0.00"),
        "wallets": [],
        "fx": {
            "rate": Decimal("1.08"),
            "date": date(2026, 6, 10),
            "source": "frankfurter",
            "provider": "ecb",
        },
        "eur_total": Decimal("0.00"),
        "eur_total_complete": True,
    }

    html = render_balances(resumen)

    assert "1.08" in html and "2026-06-10" in html and "frankfurter" in html


def test_render_links_y_patas_muestran_beneficio_estado_y_origen() -> None:
    enlace = {
        "id": 7,
        "link_date": date(2026, 6, 10),
        "link_kind": "p2p",
        "counterparty_alias": "Ana <script>",
        "eur_in": Decimal("100.00"),
        "eur_out": Decimal("92.59"),
        "fee_eur": Decimal("0.00"),
        "profit_eur": Decimal("7.41"),
        "status": "ok",
        "is_active": True,
        "wallet_inactive": False,
        "legs": [
            {
                "side": "incoming",
                "source_kind": "bank",
                "source_id": 1,
                "asset_code": "EUR",
                "amount_linked": Decimal("100.00"),
                "eur_value": Decimal("100.00"),
                "valuation_status": "ok",
                "usd_price": None,
                "fx_rate_eur_usd": None,
                "fx_rate_date": None,
                "fx_source": "eur",
                "fx_provider": None,
            },
            {
                "side": "outgoing",
                "source_kind": "chain",
                "source_id": 2,
                "asset_code": "USDC_BASE",
                "amount_linked": Decimal("100"),
                "eur_value": Decimal("92.59"),
                "valuation_status": "ok",
                "usd_price": None,
                "fx_rate_eur_usd": Decimal("1.08"),
                "fx_rate_date": date(2026, 6, 10),
                "fx_source": "frankfurter",
                "fx_provider": "ecb",
            },
        ],
    }

    tabla = render_links([enlace])
    patas = render_link_legs(enlace)

    assert "7.41" in tabla and "ok" in tabla
    assert "&lt;script&gt;" in tabla and "<script>" not in tabla
    assert "EUR/USD 1.08" in patas and "fecha efectiva 2026-06-10" in patas
    assert "frankfurter (ecb)" in patas


def test_render_listado_vacio_y_periodos() -> None:
    assert "No hay enlaces" in render_links([])
    assert "Sin enlaces activos" in render_periods("day", {"buckets": [], "totals": {}})

    resultado = {
        "buckets": [
            {
                "key": "2026-W53",
                "eur_in": Decimal("20.00"),
                "eur_out": Decimal("15.00"),
                "fee_eur": Decimal("0.00"),
                "profit_eur": Decimal("5.00"),
                "links": 2,
                "pending": 0,
            }
        ],
        "totals": {
            "key": "total",
            "eur_in": Decimal("20.00"),
            "eur_out": Decimal("15.00"),
            "fee_eur": Decimal("0.00"),
            "profit_eur": Decimal("5.00"),
            "links": 2,
            "pending": 0,
        },
    }
    html = render_periods("week", resultado)
    assert "2026-W53" in html and "Semana ISO" in html and "Total" in html


def test_error_se_muestra_saneado_sin_importes() -> None:
    html = render_error(DomainError("El importe supera el pendiente", code="X"), "guardar")

    assert "El importe supera el pendiente" in html
    assert "Error al guardar" in html


@pytest.mark.parametrize("texto, valor", [("12,5", Decimal("12.5")), ("", None)])
def test_importes_del_formulario_son_decimal(texto: str, valor: Any) -> None:
    assert accounts_hub._parse_decimal(texto, "Importe") == valor


def test_importe_del_formulario_no_numerico_se_rechaza() -> None:
    with pytest.raises(DomainError):
        accounts_hub._parse_decimal("abc", "Importe")
    with pytest.raises(DomainError):
        accounts_hub._parse_decimal("NaN", "Importe")
    with pytest.raises(DomainError):
        accounts_hub._parse_date("2026-13-01", "Fecha")
