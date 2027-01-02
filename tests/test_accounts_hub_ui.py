"""Cuaderno ``accounts_hub``: capas, exportación, presentación y cuaderno (escenario 12).

La presentación se prueba con las funciones ``render_*`` y con el árbol de widgets de
``build_accounts_hub``, como hacen los demás cuadernos. No hay navegador. Los servicios leen la
base de prueba y ninguna prueba sale a la red.
"""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from cuaderno_helpers import celdas_de_codigo
from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    banco,
    bloquear_red,
    cachear_tipo,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    movimiento_enlace,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import ExchangeRate, TransferLink
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.ui import accounts_hub, show_accounts_hub
from crypto_manager.ui.accounts_hub import (
    build_accounts_hub,
    render_balances,
    render_error,
    render_link_legs,
    render_link_summary,
    render_links,
    render_periods,
)
from crypto_manager.ui.theme import ROW_SELECTED_CLASS

pytestmark = [pytest.mark.ui, pytest.mark.cuadernos]

ROOT = Path(__file__).resolve().parents[1]
UI = ROOT / "src/crypto_manager/ui"
PROHIBIDOS = {"models", "banking", "blockchain", "web3"}


@pytest.fixture(autouse=True)
def _fuente_sin_tipo(instalar_tipos: Any) -> None:
    """La fuente de tipos no responde: el cuaderno muestra «sin tipo» en vez de salir a la red."""
    instalar_tipos({})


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

    notebook_fuentes = [fuente for fuente in celdas_de_codigo("accounts_hub") if fuente.strip()]
    assert len(notebook_fuentes) == 1
    assert "from crypto_manager.ui import show_accounts_hub" in notebook_fuentes[0]
    assert "show_accounts_hub()" in notebook_fuentes[0]


def test_build_muestra_el_cuaderno_con_su_estructura(settings: Settings) -> None:
    raiz = build_accounts_hub(settings)

    assert isinstance(raiz, widgets.VBox)
    botones = [w.description for w in _recorrer(raiz) if isinstance(w, widgets.Button)]
    assert "Guardar enlace" in botones
    assert "Dar de baja" in botones
    assert "Aplicar filtros" in botones
    assert not any(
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

    assert "1.200,00" in html and "300,00" in html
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
    assert "212,59" in html and "92,59" in html and "46,30" in html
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
    assert "Total EUR:</strong> 212,59" in completo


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

    assert "1,08" in html and "2026-06-10" in html and "frankfurter" in html


def test_tabla_de_saldos_sin_unidades_y_filas_de_dos_celdas() -> None:
    """RF-31: la tabla de saldos tiene «Cuenta» y «Valor EUR», sin «Unidades»; cada fila de banco,
    efectivo y cartera tiene dos celdas, y el tipo, el total y el aviso de incompletas se conservan."""
    resumen = _resumen_saldos(
        [_fila_cartera("Ana", total="92.59"), _fila_cartera("Beto", pending=1, total="0.00")],
        completo=False,
    )

    html = render_balances(resumen)

    assert "<th>Cuenta</th><th>Valor EUR</th>" in html
    assert "Unidades" not in html
    filas = re.findall(r"<tr[^>]*>(.*?)</tr>", html)
    cuerpo = [fila for fila in filas if "<td>" in fila]
    assert len(cuerpo) == 4
    for fila in cuerpo:
        assert len(re.findall(r"<td>", fila)) == 2
    assert "<td>Banco EUR (último saldo AIS)</td><td>100,00</td>" in html
    assert "<td>Efectivo EUR</td><td>20,00</td>" in html
    assert "<td>Wallet · Ana</td><td>92,59</td>" in html
    assert "incompleta: 1 token sin valor EUR" in html
    assert "Tipo EUR/USD 1,08 del 2026-06-10 · origen frankfurter" in html
    assert "<strong>Total EUR:</strong> 212,59" in html
    assert "Hay wallets con tokens sin valor EUR" in html


def _textos_html(widget: widgets.Widget) -> str:
    """Une el ``value`` de todos los ``widgets.HTML`` del árbol de una rejilla."""
    partes: list[str] = []
    pendientes: list[widgets.Widget] = [widget]
    while pendientes:
        actual = pendientes.pop(0)
        if isinstance(actual, widgets.HTML):
            partes.append(actual.value)
        pendientes.extend(getattr(actual, "children", ()))
    return "\n".join(partes)


def test_render_links_y_movimientos_muestran_beneficio_estado_y_origen() -> None:
    enlace = {
        "id": 7,
        "link_date": date(2026, 6, 10),
        "notes": "Pago <script>",
        "eur_in": Decimal("100.00"),
        "eur_out": Decimal("92.59"),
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
                "amount": Decimal("100.00"),
                "eur_value": Decimal("100.00"),
                "valuation_status": "ok",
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
                "amount": Decimal("100"),
                "eur_value": Decimal("92.59"),
                "valuation_status": "ok",
                "fx_rate_eur_usd": Decimal("1.08"),
                "fx_rate_date": date(2026, 6, 10),
                "fx_source": "frankfurter",
                "fx_provider": "ecb",
            },
        ],
    }

    listado = _textos_html(render_links([enlace]))
    resumen = render_link_summary(enlace)
    movimientos = render_link_legs(enlace)

    # RF-32 y RF-36: el listado no muestra tipo, contraparte ni nota.
    assert "Tipo" not in listado and "Contraparte" not in listado
    assert "script" not in listado and "Pago" not in listado
    assert "7,41" in listado and "ok" in listado
    # RF-35 y RF-36: el resumen muestra la nota escapada y el tanto efectivo, sin contraparte.
    assert "Contraparte" not in resumen and "<td>propia</td>" not in resumen
    assert "Pago &lt;script&gt;" in resumen and "<script>" not in resumen
    assert "8,00" in resumen and "7,41" in resumen and "ok" in resumen
    assert "EUR/USD 1,08" in movimientos and "fecha efectiva 2026-06-10" in movimientos
    assert "frankfurter (ecb)" in movimientos
    assert "Tipo o precio" not in movimientos and "precio " not in movimientos


def test_render_listado_vacio_y_periodos() -> None:
    assert "No hay enlaces" in _textos_html(render_links([]))
    assert "Sin enlaces activos" in render_periods("day", {"buckets": [], "totals": {}})

    resultado = {
        "buckets": [
            {
                "key": "2026-W53",
                "eur_in": Decimal("20.00"),
                "eur_out": Decimal("15.00"),
                "profit_eur": Decimal("5.00"),
                "links": 2,
                "pending": 0,
            }
        ],
        "totals": {
            "key": "total",
            "eur_in": Decimal("20.00"),
            "eur_out": Decimal("15.00"),
            "profit_eur": Decimal("5.00"),
            "links": 2,
            "pending": 0,
        },
    }
    html = render_periods("week", resultado)
    assert "2026-W53" in html and "Semana ISO" in html and "Total" in html
    assert "Comisiones" not in html
    assert "<th>Beneficio EUR</th>" in html


def test_error_se_muestra_saneado_sin_importes() -> None:
    html = render_error(DomainError("El importe supera el pendiente", code="X"), "guardar")

    assert "El importe supera el pendiente" in html
    assert "Error al guardar" in html


def test_fecha_del_filtro_no_valida_se_rechaza() -> None:
    with pytest.raises(DomainError):
        accounts_hub._parse_date("2026-13-01", "Fecha")
    assert accounts_hub._parse_date("", "Fecha") is None


# ----- RF-19 a RF-21: comisión en porcentaje, estado unificado y selección por fila ----------

JUNIO_10 = date(2026, 6, 10)


def _enlace_listado(**cambios: Any) -> dict[str, Any]:
    """Fila de ``TransferLinkService.list_links`` con los campos que lee el listado."""
    fila: dict[str, Any] = {
        "id": 1,
        "link_date": JUNIO_10,
        "notes": "",
        "eur_in": Decimal("596.48"),
        "eur_out": Decimal("600.00"),
        "profit_eur": Decimal("-3.52"),
        "status": "ok",
        "is_active": True,
        "wallet_inactive": False,
        "legs": [],
    }
    fila.update(cambios)
    return fila


def test_tanto_efectivo_es_con_signo_y_redondeo_half_up() -> None:
    """RF-36: beneficio ÷ salida × 100, dos decimales ROUND_HALF_UP; negativo en pérdida."""
    assert accounts_hub._efectivo_pct(Decimal("-3.52"), Decimal("600.00")) == "-0,59"
    assert accounts_hub._efectivo_pct(Decimal("7.41"), Decimal("92.59")) == "8,00"
    assert accounts_hub._efectivo_pct(Decimal("2.345"), Decimal("100")) == "2,35"
    assert accounts_hub._efectivo_pct(Decimal("0"), Decimal("100")) == "0,00"


def test_tanto_efectivo_sin_valor_sin_beneficio_o_con_salida_cero() -> None:
    """RF-36 y RF-45: sin beneficio o sin salida no hay cifra; salida cero, «sin valor»."""
    assert accounts_hub._efectivo_pct(None, Decimal("100")) == "sin valor"
    assert accounts_hub._efectivo_pct(Decimal("5"), None) == "sin valor"
    assert accounts_hub._efectivo_pct(Decimal("5"), Decimal("0")) == "sin valor"


def test_link_status_aplica_el_primero_que_corresponda() -> None:
    """RF-20 y RF-45: dado de baja gana a cartera inactiva; si no, ok. No hay estado pendiente."""
    assert accounts_hub._link_status(
        {"is_active": False, "wallet_inactive": True, "status": "ok"}
    ) == ("dado de baja")
    assert accounts_hub._link_status(
        {"is_active": True, "wallet_inactive": True, "status": "ok"}
    ) == ("cartera inactiva")
    assert accounts_hub._link_status(
        {"is_active": True, "wallet_inactive": False, "status": "ok"}
    ) == ("ok")


def test_listado_muestra_tanto_efectivo_y_no_campos_retirados() -> None:
    """RF-36: cabecera «Tanto efectivo %»; sin «Tipo», «Comisión» ni «Aviso»."""
    texto = _textos_html(render_links([_enlace_listado()]))

    assert "Tanto efectivo %" in texto
    assert "Comisión" not in texto
    assert ">Tipo</strong>" not in texto
    assert "Aviso" not in texto
    assert ">-0,59</div>" in texto
    assert ">-3,52</div>" in texto


def test_listado_estado_unificado_en_una_sola_celda() -> None:
    """RF-20, RF-45 y RF-03: la celda Estado muestra un solo valor como distintivo del tema."""
    filas = [
        _enlace_listado(id=1, is_active=False, wallet_inactive=True),
        _enlace_listado(id=2, wallet_inactive=True),
        _enlace_listado(id=3, profit_eur=None),
        _enlace_listado(id=4),
    ]
    texto = _textos_html(render_links(filas))

    for estado, clase in (
        ("dado de baja", "cm-badge-inactive"),
        ("cartera inactiva", "cm-badge-inactive"),
        ("ok", "cm-badge"),
    ):
        assert f'class="{clase}">{estado}</span>' in texto
    assert texto.count(">dado de baja</span>") == 1
    assert texto.count(">cartera inactiva</span>") == 1
    assert "pendiente" not in texto


def test_detalle_explica_el_motivo_de_baja_y_de_cartera_inactiva() -> None:
    """RF-20: el detalle da el motivo cuando el estado es «dado de baja» o «cartera inactiva»."""
    baja = render_link_legs(_enlace_listado(is_active=False, wallet_inactive=True))
    cartera_inactiva = render_link_legs(_enlace_listado(wallet_inactive=True))
    activo = render_link_legs(_enlace_listado())

    assert "no suma en los periodos" in baja
    assert "una cartera de este enlace está inactiva" in cartera_inactiva
    assert "no suma en los periodos" not in cartera_inactiva
    assert "inactiva" not in activo


def _boton_de_fila(listado: widgets.Widget, link_id: int) -> widgets.Button:
    """Botón de la fila cuyo Id es ``link_id``: la segunda celda de la fila es el identificador."""
    for fila in listado.children:
        if not isinstance(fila, widgets.HBox) or "cm-row-head" in fila._dom_classes:
            continue
        celda_id = fila.children[1]
        if isinstance(celda_id, widgets.HTML) and celda_id.value == (
            f'<div class="cm-cell">{link_id}</div>'
        ):
            return next(w for w in fila.children[0].children if isinstance(w, widgets.Button))
    raise AssertionError(f"No hay botón para el enlace {link_id}")


def _rejilla(raiz: widgets.Widget) -> widgets.VBox:
    """Contenedor de filas del listado: el ``VBox`` cuya cabecera lleva la clase de cabecera."""
    for widget in _recorrer(raiz):
        if isinstance(widget, widgets.VBox) and any(
            isinstance(h, widgets.HBox) and "cm-row-head" in h._dom_classes for h in widget.children
        ):
            return widget
    raise AssertionError("No hay listado de enlaces")


def _filas_lista(raiz: widgets.Widget) -> list[widgets.HBox]:
    """Filas de datos del listado: las que llevan la clase de fila, sin la cabecera."""
    return [
        h
        for h in _rejilla(raiz).children
        if isinstance(h, widgets.HBox)
        and "cm-row" in h._dom_classes
        and "cm-row-head" not in h._dom_classes
    ]


def _grupo_paginacion(raiz: widgets.Widget) -> widgets.HBox:
    """Caja de paginación del listado: el grupo unido del tema (`cm-join`)."""
    return next(h for h in _recorrer(raiz) if "cm-join" in h._dom_classes)


def _boton_pagina(raiz: widgets.Widget, texto: str) -> widgets.Button:
    return next(b for b in _grupo_paginacion(raiz).children if b.description == texto)


def _boton_fila(fila: widgets.HBox) -> widgets.Button:
    """Botón de selección de una fila de datos: va envuelto en su celda común."""
    return next(w for w in fila.children[0].children if isinstance(w, widgets.Button))


def _hay_boton(raiz: widgets.Widget, descripcion: str) -> bool:
    return any(
        isinstance(w, widgets.Button) and w.description == descripcion for w in _recorrer(raiz)
    )


def _en_tarjeta(raiz: widgets.Widget, objetivo: widgets.Widget) -> bool:
    """Si algún contenedor del árbol con la clase de tarjeta del tema contiene a ``objetivo``."""
    pila: list[tuple[widgets.Widget, bool]] = [(raiz, False)]
    while pila:
        widget, dentro = pila.pop()
        if widget is objetivo:
            return dentro
        dentro = dentro or "cm-card" in getattr(widget, "_dom_classes", ())
        pila.extend((hijo, dentro) for hijo in getattr(widget, "children", ()) or ())
    return False


def _boton(raiz: widgets.Widget, descripcion: str) -> widgets.Button:
    for widget in _recorrer(raiz):
        if isinstance(widget, widgets.Button) and widget.description == descripcion:
            return widget
    raise AssertionError(f"No se encontró botón {descripcion!r}")


def _casilla(raiz: widgets.Widget, descripcion: str) -> widgets.Checkbox:
    for widget in _recorrer(raiz):
        if isinstance(widget, widgets.Checkbox) and widget.description == descripcion:
            return widget
    raise AssertionError(f"No se encontró casilla {descripcion!r}")


def _dos_enlaces(session: Session, settings: Settings, instalar_tipos: Any) -> tuple[int, int]:
    """Dos enlaces de USDC en USDC_BASE, de 100 y 50 unidades, con tipo 1.08 el 10 de junio."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    servicio = TransferLinkService(session, settings)
    ids: list[int] = []
    for importe in ("100.00", "50.00"):
        entrada = banco(session, dia=JUNIO_10, importe=importe, direccion="incoming")
        salida = cadena(
            session,
            cartera(session),
            code="USDC_BASE",
            dia=JUNIO_10,
            importe=importe.removesuffix(".00"),
            direccion="outgoing",
        )
        session.commit()
        creado = servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", salida.id),
                notas=f"Nota {importe}",
            )
        )
        ids.append(creado["id"])
    session.commit()
    return ids[0], ids[1]


def _enlaces_n(session: Session, settings: Settings, instalar_tipos: Any, n: int) -> list[int]:
    """n enlaces de USDC en USDC_BASE con importes distintos, todos con tipo local en caché."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    servicio = TransferLinkService(session, settings)
    ids: list[int] = []
    for k in range(n):
        entrada = banco(session, dia=JUNIO_10, importe=f"{100 + k}.00", direccion="incoming")
        salida = cadena(
            session,
            cartera(session),
            code="USDC_BASE",
            dia=JUNIO_10,
            importe=str(100 + k),
            direccion="outgoing",
        )
        session.commit()
        creado = servicio.create_link(
            enlace(
                entrada=movimiento_enlace("bank", entrada.id),
                salida=movimiento_enlace("chain", salida.id),
                notas=f"Nota {k}",
            )
        )
        ids.append(creado["id"])
    session.commit()
    return ids


def test_seleccion_por_fila_resalta_y_actualiza_el_detalle(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-21: el botón de la fila la marca como seleccionada y el detalle cambia sin más acciones."""
    primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)

    assert not any(
        isinstance(w, widgets.Dropdown) and w.description == "Detalle del enlace"
        for w in _recorrer(viewer)
    )
    boton_segundo = _boton_de_fila(_rejilla(viewer), segundo)
    assert boton_segundo.tooltip == "Ver el detalle de este enlace"
    boton_segundo.click()

    assert _boton_de_fila(_rejilla(viewer), segundo).description == "Seleccionado"
    assert _boton_de_fila(_rejilla(viewer), primero).description == "Seleccionar"
    assert "<td>50</td><td>USDC_BASE</td>" in _detalle(viewer)
    assert "<td>100</td><td>USDC_BASE</td>" not in _detalle(viewer)

    _boton_de_fila(_rejilla(viewer), primero).click()

    assert "<td>100</td><td>USDC_BASE</td>" in _detalle(viewer)
    assert "<td>50</td><td>USDC_BASE</td>" not in _detalle(viewer)


def _detalle(raiz: widgets.Widget) -> str:
    """Texto del panel de detalle: el ``widgets.HTML`` con la tabla de movimientos del enlace."""
    for widget in _recorrer(raiz):
        if isinstance(widget, widgets.HTML) and "Tipo aplicado" in widget.value:
            return widget.value
    raise AssertionError("No hay detalle de movimientos")


def test_boton_de_fila_dada_de_baja_esta_deshabilitado(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-21: un enlace dado de baja no tiene botón de selección activo."""
    primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    TransferLinkService(session, settings).deactivate_link(
        segundo, confirm=True, reason="Prueba de baja"
    )
    session.commit()
    viewer = build_accounts_hub(settings)
    _casilla(viewer, "Incluir dados de baja").value = True
    _boton(viewer, "Aplicar filtros").click()

    assert _boton_de_fila(_rejilla(viewer), segundo).disabled is True
    assert _boton_de_fila(_rejilla(viewer), segundo).tooltip == "Ver el detalle de este enlace"
    assert _boton_de_fila(_rejilla(viewer), primero).disabled is False


def test_seleccion_se_conserva_al_refrescar_si_sigue_activa(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-21: al refrescar, el enlace seleccionado que sigue activo se conserva."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), segundo).click()

    _boton(viewer, "Aplicar filtros").click()

    assert _boton_de_fila(_rejilla(viewer), segundo).description == "Seleccionado"


def test_listado_filas_con_clases_del_tema(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 2 y RF-04: cabecera marcada, celdas comunes, selección resaltada y distintivos.

    Con enlaces activos y uno dado de baja visible, ninguna fila conserva estilos en línea.
    """
    primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    TransferLinkService(session, settings).deactivate_link(
        segundo, confirm=True, reason="Prueba de baja"
    )
    session.commit()
    viewer = build_accounts_hub(settings)
    _casilla(viewer, "Incluir dados de baja").value = True
    _boton(viewer, "Aplicar filtros").click()

    listado = _rejilla(viewer)
    cabecera = listado.children[0]
    assert "cm-row" in cabecera._dom_classes
    assert "cm-row-head" in cabecera._dom_classes
    assert "cm-list-head" in cabecera._dom_classes
    filas = _filas_lista(viewer)
    assert len(filas) == 2
    for fila in filas:
        assert "cm-row" in fila._dom_classes
        for celda in fila.children:
            if isinstance(celda, widgets.HBox):
                assert "cm-cell" in celda._dom_classes
            else:
                assert 'class="cm-cell"' in celda.value
    seleccionadas = [f for f in filas if ROW_SELECTED_CLASS in f._dom_classes]
    assert len(seleccionadas) == 1, "una sola fila resaltada con la clase del tema"
    assert seleccionadas[0].children[1].value == f'<div class="cm-cell">{primero}</div>'
    assert _boton_fila(filas[0]).tooltip == "Ver el detalle de este enlace"
    texto = _textos_html(listado)
    assert '<span class="cm-badge">ok</span>' in texto
    assert '<span class="cm-badge-inactive">dado de baja</span>' in texto
    assert 'style="padding' not in texto


def test_listado_se_paga_de_diez_con_control_comun(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-05 y escenario 3: diez filas por página, contador, join con activa y selección visible."""
    _enlaces_n(session, settings, instalar_tipos, 12)
    viewer = build_accounts_hub(settings)

    filas = _filas_lista(viewer)
    assert len(filas) == 10
    assert "Página 1 de 2 · 12 enlaces" in _html(viewer)
    assert [b.description for b in _grupo_paginacion(viewer).children] == ["«", "1", "2", "»"]
    assert [
        b.description
        for b in _grupo_paginacion(viewer).children
        if "cm-join-active" in b._dom_classes
    ] == ["1"]

    _boton_fila(filas[1]).click()
    assert sum(ROW_SELECTED_CLASS in f._dom_classes for f in _filas_lista(viewer)) == 1

    _boton_pagina(viewer, "2").click()

    filas = _filas_lista(viewer)
    assert len(filas) == 2
    assert "Página 2 de 2 · 12 enlaces" in _html(viewer)
    assert [
        b.description
        for b in _grupo_paginacion(viewer).children
        if "cm-join-active" in b._dom_classes
    ] == ["2"]
    assert ROW_SELECTED_CLASS in filas[0]._dom_classes, "la selección sigue a la página visible"


def test_aplicar_filtros_vuelve_a_la_primera_pagina(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-03: al aplicar filtros la página visible vuelve a la primera y la selección la sigue."""
    _enlaces_n(session, settings, instalar_tipos, 12)
    viewer = build_accounts_hub(settings)
    _boton_pagina(viewer, "2").click()
    assert "Página 2 de 2" in _html(viewer)

    _boton(viewer, "Aplicar filtros").click()

    assert "Página 1 de 2 · 12 enlaces" in _html(viewer)
    assert ROW_SELECTED_CLASS in _filas_lista(viewer)[0]._dom_classes


def test_fecha_de_filtro_invalida_mantiene_el_banner_sin_borrar_secciones(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-02: la fecha inválida deja su banner en la sección de enlaces y conserva las demás."""
    _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    filas_antes = len(_filas_lista(viewer))
    assert filas_antes == 2

    _campo(viewer, "Desde").value = "2026-13-01"
    _boton(viewer, "Aplicar filtros").click()

    texto = _html(viewer)
    assert "fecha no válida, use AAAA-MM-DD" in texto
    assert len(_filas_lista(viewer)) == filas_antes, "el listado conserva sus filas"
    assert "Total EUR:" in texto, "saldos intactos"
    assert "<th>Transacciones</th>" in texto or "Sin enlaces activos" in texto


def test_listado_vacio_sin_paginacion_ni_contador(settings: Settings) -> None:
    """CB-01: sin enlaces que cumplan los filtros queda el estado vacío, sin paginación ni contador."""
    viewer = build_accounts_hub(settings)

    assert "No hay enlaces" in _html(viewer)
    assert _grupo_paginacion(viewer).children == ()
    assert "Página" not in _html(viewer)


def test_filtros_en_grupo_del_tema_con_ancho_comun(settings: Settings) -> None:
    """RF-06: los filtros van en el contenedor común, con campos al ancho y etiqueta del tema."""
    viewer = build_accounts_hub(settings)

    grupo = next(h for h in _recorrer(viewer) if "cm-filter-group" in h._dom_classes)
    filas = [h for h in grupo.children if "cm-filter-row" in h._dom_classes]
    assert len(filas) == 2
    campos = [c for fila in filas for c in fila.children if "cm-filter-field" in c._dom_classes]
    assert [c.description for c in campos] == ["Desde", "Hasta"]
    assert all(c.layout.width == "300px" for c in campos)
    assert all(c.style.description_width == "110px" for c in campos)


def test_formulario_y_periodicidad_usan_el_estilo_comun_de_campo(settings: Settings) -> None:
    """RF-07: «Entrada», «Salida», «Nota» y la periodicidad comparten el ancho de etiqueta del tema."""
    viewer = build_accounts_hub(settings)
    periodicidad = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.Dropdown) and w.description == "Periodicidad"
    )

    for campo in (
        _combobox(viewer, "Entrada"),
        _combobox(viewer, "Salida"),
        _campo(viewer, "Nota"),
        periodicidad,
    ):
        assert campo.style.description_width == "110px"


def test_corregir_y_dar_de_baja_actuan_sobre_el_seleccionado(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-21: «Corregir seleccionado» y «Dar de baja» usan el enlace marcado por fila."""
    primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)

    _boton_de_fila(_rejilla(viewer), primero).click()
    _boton(viewer, "Corregir seleccionado").click()
    assert any(
        isinstance(w, widgets.HTML) and f"Corregir enlace {primero}" in w.value
        for w in _recorrer(viewer)
    )

    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")
    boton_baja.click()

    session.expire_all()
    assert TransferLinkService(session, settings).get_link(segundo)["is_active"] is True
    assert boton_baja.description == "Confirmar baja · pulsa de nuevo"

    boton_baja.click()

    session.expire_all()
    servicio = TransferLinkService(session, settings)
    assert servicio.get_link(segundo)["is_active"] is False
    assert servicio.get_link(primero)["is_active"] is True


def _movimientos_de_ejemplo() -> dict[str, Any]:
    """Enlace con un movimiento de entrada en banco y otro de salida on-chain, para la tabla de movimientos."""
    comun = {
        "valuation_status": "ok",
        "fx_rate_eur_usd": None,
        "fx_rate_date": None,
        "fx_source": "eur",
        "fx_provider": None,
    }
    return {
        "legs": [
            {
                **comun,
                "side": "incoming",
                "source_kind": "bank",
                "source_id": 1,
                "asset_code": "EUR",
                "amount": Decimal("100.00"),
                "eur_value": Decimal("100.00"),
            },
            {
                **comun,
                "side": "outgoing",
                "source_kind": "chain",
                "source_id": 2,
                "asset_code": "USDC_BASE",
                "amount": Decimal("100"),
                "eur_value": Decimal("92.59"),
                "fx_source": "frankfurter",
            },
        ],
        "status": "ok",
        "is_active": True,
        "wallet_inactive": False,
        "notes": "",
    }


def test_movimientos_muestran_sentido_y_columnas_separadas() -> None:
    """RF-23 y RF-25: cabecera «Sentido», sin «Movimiento», y una columna por dato, en orden."""
    movimientos = render_link_legs(_movimientos_de_ejemplo())

    assert "<th>Sentido</th>" in movimientos and "<th>Movimiento</th>" not in movimientos
    assert (
        "<th>Sentido</th><th>Origen</th><th>Identificador</th><th>Importe</th>"
        "<th>Activo</th><th>Valor EUR</th><th>Tipo aplicado</th><th>Fuente</th>"
    ) in movimientos


def test_movimientos_separan_origen_identificador_importe_y_activo() -> None:
    """RF-25: origen solo con el tipo, identificador con #, importe solo número, activo con código."""
    movimientos = render_link_legs(_movimientos_de_ejemplo())

    assert "<td>entrada</td><td>banco</td><td>#1</td><td>100,00</td><td>EUR</td>" in movimientos
    assert (
        "<td>salida</td><td>on-chain</td><td>#2</td><td>100</td><td>USDC_BASE</td>" in movimientos
    )
    assert "banco #1" not in movimientos and "on-chain #2" not in movimientos
    assert "100,00 EUR" not in movimientos and "100 USDC_BASE" not in movimientos


def test_baja_no_tiene_casilla_ni_boton_de_cancelar(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-24 y RF-27: no hay casilla «Confirmo la baja»; «Cancelar» aparece solo con la baja
    armada, desarma sin dar de baja y vuelve a ocultarse."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    descripciones = [w.description for w in _recorrer(viewer) if hasattr(w, "description")]

    assert not any("Confirmo" in d for d in descripciones)
    assert not any(
        isinstance(w, widgets.Checkbox) and "Confirmo" in w.description for w in _recorrer(viewer)
    )
    assert _boton(viewer, "Cancelar").layout.display == "none"

    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")
    boton_baja.click()
    assert boton_baja.description == "Confirmar baja · pulsa de nuevo"
    assert _boton(viewer, "Cancelar").layout.display == ""

    _boton(viewer, "Cancelar").click()

    assert boton_baja.description == "Dar de baja"
    assert _boton(viewer, "Cancelar").layout.display == "none"
    session.expire_all()
    assert TransferLinkService(session, settings).get_link(segundo)["is_active"] is True


def test_baja_primer_clic_no_da_de_baja_y_refrescar_desarma(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-24: el primer clic arma el botón sin dar de baja; refrescar lo devuelve a «Dar de baja»."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")

    boton_baja.click()
    assert boton_baja.description == "Confirmar baja · pulsa de nuevo"
    _boton(viewer, "Aplicar filtros").click()

    assert boton_baja.description == "Dar de baja"
    session.expire_all()
    assert TransferLinkService(session, settings).get_link(segundo)["is_active"] is True


def test_baja_cambiar_de_enlace_desarma_el_boton(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-24: cambiar el enlace seleccionado tras el primer clic desarma y no da de baja nada."""
    primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")
    boton_baja.click()

    _boton_de_fila(_rejilla(viewer), primero).click()

    assert boton_baja.description == "Dar de baja"
    session.expire_all()
    servicio = TransferLinkService(session, settings)
    assert servicio.get_link(segundo)["is_active"] is True
    assert servicio.get_link(primero)["is_active"] is True


def test_baja_con_error_devuelve_el_boton_a_dar_de_baja(
    session: Session, settings: Settings, instalar_tipos: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-24: si la baja falla tras el segundo clic, el botón vuelve a «Dar de baja»."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")
    boton_baja.click()

    def fallo(*_args: object, **_kwargs: object) -> None:
        raise DomainError("Fallo simulado", code="FALLO_SIMULADO")

    monkeypatch.setattr(TransferLinkService, "deactivate_link", fallo)
    boton_baja.click()

    assert boton_baja.description == "Dar de baja"
    assert "Error al dar de baja el enlace: Fallo simulado" in _html(viewer)


def test_baja_con_exito_deja_el_boton_en_dar_de_baja(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-24: tras la baja con éxito, el botón vuelve a «Dar de baja»."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), segundo).click()
    boton_baja = _boton(viewer, "Dar de baja")
    boton_baja.click()

    boton_baja.click()

    assert boton_baja.description == "Dar de baja"
    session.expire_all()
    assert TransferLinkService(session, settings).get_link(segundo)["is_active"] is False


# ----- RF-29 a RF-30: resumen del enlace seleccionado y listado ---------


def test_sin_enlace_seleccionado_muestra_el_resumen_vacio(
    settings: Settings, instalar_tipos: Any
) -> None:
    """RF-29: sin enlace seleccionado, el resumen dice «Sin enlace seleccionado.»."""
    instalar_tipos({})
    viewer = build_accounts_hub(settings)

    assert "Sin enlace seleccionado." in _html(viewer)


def test_resumen_muestra_tanto_efectivo_estado_y_nota_y_coincide_con_el_listado() -> None:
    """RF-29, RF-35 y RF-36: la ficha trae id, fecha, tanto efectivo, beneficio, estado y nota;
    el tanto efectivo coincide con el del listado."""
    enlace = _enlace_listado(notes="Cena de grupo")

    resumen = render_link_summary(enlace)
    listado = _textos_html(render_links([enlace]))

    # RF-02: tarjeta con la cuadrícula ``cm-detail`` de pares etiqueta-valor y los seis campos.
    assert '<div class="cm-detail">' in resumen
    for label in accounts_hub._SUMMARY_LABELS:
        assert f'<div class="cm-detail-label">{label}</div>' in resumen
    assert '<div class="cm-detail-value">1</div>' in resumen
    assert '<div class="cm-detail-value">2026-06-10</div>' in resumen
    assert '<div class="cm-detail-value cm-detail-amount">-0,59</div>' in resumen
    assert '<div class="cm-detail-value cm-detail-amount">-3,52</div>' in resumen
    assert '<div class="cm-detail-value">Cena de grupo</div>' in resumen
    assert "Contraparte" not in resumen
    # RF-03: el estado de la ficha es distintivo del tema.
    assert '<span class="cm-badge">ok</span>' in resumen
    assert ">-0,59</div>" in listado


def test_resumen_sin_nota_muestra_guion_y_de_baja_da_el_motivo() -> None:
    """RF-29 y RF-03: sin nota, el valor es «—»; dado de baja sale como distintivo y da el motivo."""
    enlace = _enlace_listado(is_active=False, wallet_inactive=True)

    resumen = render_link_summary(enlace)

    assert '<div class="cm-detail-value">—</div>' in resumen
    assert '<span class="cm-badge-inactive">dado de baja</span>' in resumen
    assert "Dado de baja: no suma en los periodos." in resumen


def test_secciones_comunes_en_tarjeta_del_tema() -> None:
    """RF-01: saldos, movimientos, ficha y resultado por periodo se envuelven en tarjeta común."""
    resumen = render_balances(_resumen_saldos([_fila_cartera("Ana")]))
    ficha = render_link_summary(_enlace_listado())
    movimientos = render_link_legs(_movimientos_de_ejemplo())
    periodos = render_periods("month", _resultado_periodos())
    vacio = render_periods("day", {"buckets": [], "totals": {}})

    for html in (resumen, ficha, movimientos, periodos, vacio):
        assert html.startswith('<div class="cm-card">')
    assert ficha.index("cm-card-title") < ficha.index("cm-detail-label")


def test_secciones_del_cuaderno_en_tarjetas_comunes(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 1 y RF-01: recorrido del árbol: las cinco secciones van dentro de una tarjeta.

    Las secciones pintadas como HTML llevan el contenido en un ``div`` de tarjeta del tema; el
    listado y el formulario, los controles del árbol, cuelgan de un contenedor con esa clase,
    como la tabla y el formulario de ``wallet_registry``.
    """
    _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)

    saldos = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.HTML) and "Total EUR:" in w.value
    )
    assert 'class="cm-card"' in saldos.value, "saldos dentro de la tarjeta del tema"
    ficha = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML) and 'class="cm-detail-label"' in w.value
    )
    assert 'class="cm-card"' in ficha.value, "ficha del enlace dentro de la tarjeta del tema"
    periodos = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.HTML)
        and ("Sin enlaces activos" in w.value or "<th>Transacciones</th>" in w.value)
    )
    assert 'class="cm-card"' in periodos.value, (
        "resultado por periodo dentro de la tarjeta del tema"
    )
    assert _en_tarjeta(viewer, _rejilla(viewer)), "listado de enlaces dentro de la tarjeta del tema"
    formulario = _fila_que_contiene(viewer, _combobox(viewer, "Entrada"))
    assert _en_tarjeta(viewer, formulario), "formulario de alta y corrección dentro de una tarjeta"


def test_resumen_va_entre_acciones_y_detalle_y_sigue_al_seleccionado(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-29: el resumen va entre la fila de acciones y la tabla de movimientos, y cambia con la selección."""
    _primero, segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    hijos = list(viewer.children)
    indice = next(
        i
        for i, h in enumerate(hijos)
        if isinstance(h, widgets.HBox)
        and any(
            isinstance(b, widgets.Button) and b.description == "Corregir seleccionado"
            for b in h.children
        )
    )

    assert 'class="cm-card-title"' in hijos[indice + 1].value
    assert "Tipo aplicado" in hijos[indice + 2].value

    _boton_de_fila(_rejilla(viewer), segundo).click()

    ficha = hijos[indice + 1].value
    assert f'<div class="cm-detail-value">{segundo}</div>' in ficha
    assert '<div class="cm-detail-value">2026-06-10</div>' in ficha
    assert "Nota 50.00" in ficha


# ----- RF-32: formulario mínimo, nota y corrección -----------------------------------------


def _campos_del_formulario(raiz: widgets.Widget) -> set[str]:
    return {
        w.description
        for w in _recorrer(raiz)
        if isinstance(w, (widgets.Text, widgets.Dropdown, widgets.Checkbox)) and w.description
    }


def test_formulario_solo_tiene_entrada_salida_y_nota(settings: Settings) -> None:
    """RF-32 y RF-56: el alta tiene los combobox de entrada y salida y el campo «Nota»; sin los
    campos retirados (tipo, alias, comisión, fecha, importes, tipos manuales y motivo)."""
    viewer = build_accounts_hub(settings)
    campos = _campos_del_formulario(viewer)

    assert {"Entrada", "Salida", "Nota"} <= campos
    retirados = {
        "Tipo",
        "Alias",
        "Comisión",
        "Valor",
        "Fecha",
        "Motivo",
        "Importe",
        "EUR/USD",
        "Precio USD",
    }
    assert retirados.isdisjoint(campos)
    botones = {w.description for w in _recorrer(viewer) if isinstance(w, widgets.Button)}
    assert {"Guardar enlace", "Nuevo"} <= botones


# ----- RF-51 y RF-52: entrada y salida en una fila; nota junto a los botones -----------------


def _fila_que_contiene(raiz: widgets.Widget, hijo: widgets.Widget) -> widgets.HBox:
    return next(
        w
        for w in _recorrer(raiz)
        if isinstance(w, widgets.HBox) and any(c is hijo for c in w.children)
    )


def test_entrada_y_salida_van_en_una_misma_fila_con_su_descripcion(settings: Settings) -> None:
    """RF-51 y RF-56: «Entrada» y «Salida» son dos combobox de una misma fila, con su etiqueta
    propia, placeholder de prefijos y sin encabezados separados."""
    viewer = build_accounts_hub(settings)
    entrada = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.Combobox) and w.description == "Entrada"
    )
    salida = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.Combobox) and w.description == "Salida"
    )

    fila = _fila_que_contiene(viewer, entrada)

    assert isinstance(fila, widgets.HBox)
    assert list(fila.children) == [entrada, salida]
    for prefijo in ("banco:", "efectivo:", "on-chain:"):
        assert prefijo in entrada.placeholder
        assert prefijo in salida.placeholder
    for encabezado in ("<p>Entrada</p>", "<p>Salida</p>"):
        assert encabezado not in _html(viewer)
    assert not any(
        isinstance(w, widgets.HTML) and w.value.strip() in {"Entrada", "Salida"}
        for w in _recorrer(viewer)
    )


def test_nota_guardar_y_nuevo_van_en_la_misma_fila(settings: Settings) -> None:
    """RF-52: «Nota», «Guardar enlace» y «Nuevo» van en la misma fila, y esa fila no tiene más."""
    viewer = build_accounts_hub(settings)
    nota = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.Text) and w.description == "Nota"
    )
    guardar = _boton(viewer, "Guardar enlace")
    nuevo = _boton(viewer, "Nuevo")

    fila = _fila_que_contiene(viewer, nota)

    assert isinstance(fila, widgets.HBox)
    assert list(fila.children) == [nota, guardar, nuevo]
    assert not any(c is nota for c in viewer.children)


def test_entrada_salida_y_nota_no_comparten_fila_con_otros_elementos(settings: Settings) -> None:
    """RF-51 y RF-56: la fila de entrada y salida no contiene la nota ni los botones."""
    viewer = build_accounts_hub(settings)
    entrada = next(
        w
        for w in _recorrer(viewer)
        if isinstance(w, widgets.Combobox) and w.description == "Entrada"
    )
    fila = _fila_que_contiene(viewer, entrada)

    assert all(not (isinstance(c, widgets.Text) and c.description == "Nota") for c in fila.children)
    assert all(not (isinstance(c, widgets.Button)) for c in fila.children)


def test_corregir_carga_la_nota_y_guardar_la_actualiza(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-32 y RF-35: corregir muestra la nota del enlace y guardar la corrige."""
    primero, _segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _boton_de_fila(_rejilla(viewer), primero).click()
    _boton(viewer, "Corregir seleccionado").click()

    nota = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.Text) and w.description == "Nota"
    )
    assert nota.value == "Nota 100.00"
    nota.value = "Pago corregido"
    _boton(viewer, "Guardar corrección").click()

    session.expire_all()
    assert TransferLinkService(session, settings).get_link(primero)["notes"] == "Pago corregido"
    assert _boton_de_fila(_rejilla(viewer), primero).description == "Seleccionado"


def test_formulario_sin_encabezado_de_alta(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-01 y escenario 1: «Nuevo enlace» no aparece en el estado inicial, al limpiar ni tras guardar.

    El encabezado «Corregir enlace ...» sigue apareciendo al editar un enlace existente.
    """
    primero, _segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)

    assert "Nuevo enlace" not in _html(viewer)
    assert not any(
        isinstance(w, widgets.HTML) and "Nuevo enlace" in w.value for w in _recorrer(viewer)
    )

    _boton_de_fila(_rejilla(viewer), primero).click()
    _boton(viewer, "Corregir seleccionado").click()
    assert any(
        isinstance(w, widgets.HTML) and f"Corregir enlace {primero}" in w.value
        for w in _recorrer(viewer)
    )

    _boton(viewer, "Nuevo").click()

    assert "Nuevo enlace" not in _html(viewer)
    assert "Corregir enlace" not in _html(viewer)

    _boton_de_fila(_rejilla(viewer), primero).click()
    _boton(viewer, "Corregir seleccionado").click()
    nota = next(
        w for w in _recorrer(viewer) if isinstance(w, widgets.Text) and w.description == "Nota"
    )
    nota.value = "Nota tras guardar"
    _boton(viewer, "Guardar corrección").click()

    assert "Nuevo enlace" not in _html(viewer)
    session.expire_all()
    assert TransferLinkService(session, settings).get_link(primero)["notes"] == "Nota tras guardar"


# ----- RF-44: resultado por periodo con selector, columnas y fila Total ----------------------


def _resultado_periodos() -> dict[str, Any]:
    return {
        "buckets": [
            {
                "key": "2026-06",
                "eur_in": Decimal("100.00"),
                "eur_out": Decimal("92.59"),
                "profit_eur": Decimal("7.41"),
                "links": 2,
            },
            {
                "key": "2026-07",
                "eur_in": Decimal("50.00"),
                "eur_out": Decimal("0.00"),
                "profit_eur": Decimal("50.00"),
                "links": 1,
            },
        ],
        "totals": {
            "key": "total",
            "eur_in": Decimal("150.00"),
            "eur_out": Decimal("92.59"),
            "profit_eur": Decimal("57.41"),
            "links": 3,
        },
    }


def test_periodo_tiene_solo_las_columnas_de_rf_44_y_fila_total() -> None:
    """RF-44: Periodo, Recibido, Enviado, Beneficio EUR, Beneficio % y Transacciones; sin
    comisiones, valorados ni pendientes; la fila Total agrega importes, porcentaje y enlaces."""
    texto = render_periods("month", _resultado_periodos())

    cabeceras = re.findall(r"<th>(.*?)</th>", texto)
    assert cabeceras == [
        "Periodo",
        "Recibido EUR",
        "Enviado EUR",
        "Beneficio EUR",
        "Beneficio %",
        "Transacciones",
    ]
    assert "Valorados" not in texto and "Pendientes" not in texto and "Comisiones" not in texto
    filas = [
        "<td>2026-06</td><td>100,00</td><td>92,59</td><td>7,41</td><td>8,00</td><td>2</td>",
        "<td>2026-07</td><td>50,00</td><td>0,00</td><td>50,00</td><td>sin valor</td><td>1</td>",
        "<td>Total</td><td>150,00</td><td>92,59</td><td>57,41</td><td>62,00</td><td>3</td>",
    ]
    for fila in filas:
        assert fila in texto


def test_selector_de_periodicidad_empieza_en_mes_y_solo_muestra_el_elegido(
    session: Session, settings: Settings
) -> None:
    """RF-44: el selector tiene Día, Semana ISO, Mes y Año; «Mes» por defecto; al cambiarlo, la
    tabla muestra solo el periodo elegido."""
    raiz = build_accounts_hub(settings)
    selector = next(
        w
        for w in _recorrer(raiz)
        if isinstance(w, widgets.Dropdown) and w.description == "Periodicidad"
    )

    assert [label for label, _valor in selector.options] == ["Día", "Semana ISO", "Mes", "Año"]
    assert selector.value == "month"
    assert "<h4>Mes</h4>" in _html(raiz) or "Sin enlaces activos" in _html(raiz)

    selector.value = "year"

    texto = _html(raiz)
    assert "<h4>Día</h4>" not in texto and "<h4>Semana ISO</h4>" not in texto
    assert "<h4>Mes</h4>" not in texto


def test_no_hay_casilla_solo_pendientes_en_el_cuaderno(settings: Settings) -> None:
    """RF-45: se retira el filtro «Solo pendientes»."""
    raiz = build_accounts_hub(settings)

    assert not any(
        isinstance(w, widgets.Checkbox) and w.description == "Solo pendientes"
        for w in _recorrer(raiz)
    )


# ----- aislamiento de fallos por sección (decisión del titular, ronda 3) --------------------


def test_fallo_de_saldos_no_detiene_enlaces_ni_periodos(
    session: Session, settings: Settings, instalar_tipos: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si los saldos fallan, el aviso sale en su sección y el listado y los periodos cargan."""
    from crypto_manager.operations.account_overview import AccountOverviewService

    _dos_enlaces(session, settings, instalar_tipos)

    def falla(_self: Any) -> None:
        raise RuntimeError("consulta de saldos rota")

    monkeypatch.setattr(AccountOverviewService, "summary", falla)
    raiz = build_accounts_hub(settings)

    texto = _html(raiz)
    assert "Error al cargar los saldos" in texto
    assert "consulta de saldos rota" not in texto
    assert _hay_boton(_rejilla(raiz), "Seleccionar")
    assert "<th>Transacciones</th>" in texto
    assert "Error al cargar los enlaces" not in texto


def test_fallo_de_enlaces_no_detiene_saldos_ni_periodos(
    session: Session, settings: Settings, instalar_tipos: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si el listado de enlaces falla, su aviso sale en su sección y saldos y periodos cargan."""
    _dos_enlaces(session, settings, instalar_tipos)

    def falla(_self: Any, _flt: Any = None) -> None:
        raise RuntimeError("listado roto")

    monkeypatch.setattr(TransferLinkService, "list_links", falla)
    raiz = build_accounts_hub(settings)

    texto = _html(raiz)
    assert "Error al cargar los enlaces" in texto
    assert "listado roto" not in texto
    assert "Total EUR:" in texto
    assert "<th>Transacciones</th>" in texto


def test_fallo_de_periodos_no_detiene_saldos_ni_enlaces(
    session: Session, settings: Settings, instalar_tipos: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Si el resultado por periodo falla, su aviso sale en su sección y el resto carga."""
    _dos_enlaces(session, settings, instalar_tipos)

    def falla(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("periodo roto")

    monkeypatch.setattr(accounts_hub, "aggregate_profit", falla)
    raiz = build_accounts_hub(settings)

    texto = _html(raiz)
    assert "Error al calcular el resultado por periodo" in texto
    assert _hay_boton(_rejilla(raiz), "Seleccionar")
    assert "Total EUR:" in texto


# ----- RF-56 a RF-58 y CB-06 a CB-10: combobox de candidatos, opciones y guardado -------------


def _campo(raiz: widgets.Widget, descripcion: str) -> widgets.Text:
    return next(
        w for w in _recorrer(raiz) if isinstance(w, widgets.Text) and w.description == descripcion
    )


def _combobox(raiz: widgets.Widget, descripcion: str) -> widgets.Combobox:
    return next(
        w
        for w in _recorrer(raiz)
        if isinstance(w, widgets.Combobox) and w.description == descripcion
    )


def _ids(opciones: tuple[str, ...]) -> list[str]:
    """Id exacto de cada opción: el texto anterior al primer separador."""
    return [opcion.split(" · ", 1)[0] for opcion in opciones]


def _aviso(raiz: widgets.Widget, clase: str) -> str:
    return "".join(
        w.value
        for w in _recorrer(raiz)
        if isinstance(w, widgets.HTML) and f'class="{clase}"' in w.value
    )


def _sin_aviso_de_formulario(raiz: widgets.Widget) -> None:
    """Escribir no dispara avisos: ni error de guardado, ni coincidencias, ni resolución previa."""
    texto = _html(raiz)
    assert "Error al guardar el enlace" not in texto
    assert "coincide con varios movimientos" not in texto
    assert "escriba un id válido" not in texto
    assert "Recomendados" not in texto and "Coincidencias" not in texto


def _etiqueta_para(field: widgets.Combobox, ident: str) -> str:
    """Opción del desplegable cuyo id exacto es ``ident``."""
    return next(o for o in field.options if o.startswith(f"{ident} ·"))


def _pliegos_validos(session: Session, settings: Settings, instalar_tipos: Any) -> tuple[int, int]:
    """Entrada bancaria y salida on-chain elegibles, con tipo local en caché."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    cachear_tipo(session, JUNIO_10, "1.08")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="108",
        direccion="outgoing",
    )
    session.commit()
    return entrada.id, salida.id


def test_entrada_y_salida_son_dos_combobox_en_una_fila(settings: Settings) -> None:
    """RF-56: «Entrada» y «Salida» son sendos combobox en una misma fila, con placeholder."""
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    salida = _combobox(viewer, "Salida")

    fila = _fila_que_contiene(viewer, entrada)

    assert list(fila.children) == [entrada, salida]
    assert entrada is not salida
    assert isinstance(fila, widgets.HBox)


def test_desplegable_ofrece_los_diez_mas_recientes_y_omite_el_resto(
    session: Session, settings: Settings
) -> None:
    """RF-56 y CB-09: hasta 10 opciones por lado, más recientes primero; los demás quedan fuera."""
    entradas = [
        banco(
            session,
            dia=JUNIO_10 + timedelta(days=n),
            importe=f"{10 + n}.00",
            direccion="incoming",
        )
        for n in range(12)
    ]
    salidas = [
        banco(
            session,
            dia=JUNIO_10 + timedelta(days=n),
            importe=f"{20 + n}.00",
            direccion="outgoing",
        )
        for n in range(11)
    ]
    sin_tipo = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10 + timedelta(days=11),
        importe="10",
        direccion="outgoing",
    )
    session.commit()
    viewer = build_accounts_hub(settings)

    assert _ids(_combobox(viewer, "Entrada").options) == [
        f"banco:{tx.id}" for tx in reversed(entradas[2:])
    ]
    assert (
        _ids(_combobox(viewer, "Salida").options)
        == [f"on-chain:{sin_tipo.id}"] + [f"banco:{tx.id}" for tx in reversed(salidas[1:])][:9]
    )
    assert f"banco:{entradas[0].id}" not in _ids(_combobox(viewer, "Entrada").options)
    assert f"banco:{entradas[1].id}" not in _ids(_combobox(viewer, "Entrada").options)


def test_desempate_del_mismo_dia_es_por_origen_y_identificador(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-09: a igual fecha el orden es banco, efectivo, on-chain, estable entre dos arranques."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    banco_tx = banco(session, dia=JUNIO_10, importe="30.00", direccion="incoming")
    efectivo_mov = efectivo(session, dia=JUNIO_10, importe="20.00", direccion="incoming")
    cachear_tipo(session, JUNIO_10, "1.08")
    wallet = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="32.4",
        direccion="incoming",
    )
    session.commit()

    orden = _ids(_combobox(build_accounts_hub(settings), "Entrada").options)
    assert orden == [
        f"banco:{banco_tx.id}",
        f"efectivo:{efectivo_mov.id}",
        f"on-chain:{wallet.id}",
    ]
    assert _ids(_combobox(build_accounts_hub(settings), "Entrada").options) == orden


def test_etiqueta_de_opcion_es_id_cuenta_y_valor_o_sin_tipo(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-57 y escenario 4: «id · cuenta · valor EUR» con coma y dos decimales, o «sin tipo»."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    wallet = cartera(session)
    wallet.alias = "Wallet A"
    entrada = banco(session, dia=JUNIO_10, importe="600.00", direccion="incoming")
    cachear_tipo(session, JUNIO_10, "1.08")
    salida = cadena(
        session, wallet, code="USDC_BASE", dia=JUNIO_10, importe="644.20", direccion="outgoing"
    )
    sin_tipo = cadena(
        session,
        wallet,
        code="USDC_BASE",
        dia=JUNIO_10 - timedelta(days=3),
        importe="10",
        direccion="outgoing",
    )
    session.commit()
    antes = session.scalars(select(ExchangeRate)).all()
    viewer = build_accounts_hub(settings)

    assert f"banco:{entrada.id} · Banco · 600,00 EUR" in _combobox(viewer, "Entrada").options
    assert f"on-chain:{salida.id} · Wallet A · 596,48 EUR" in _combobox(viewer, "Salida").options
    assert f"on-chain:{sin_tipo.id} · Wallet A · sin tipo" in _combobox(viewer, "Salida").options
    assert session.scalars(select(ExchangeRate)).all() == antes


def test_elegir_una_opcion_deja_el_id_exacto_y_guarda_el_enlace(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 1: elegir rellena solo el id, guardar crea el enlace y retira ambas opciones."""
    entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    salida = _combobox(viewer, "Salida")

    entrada.value = _etiqueta_para(entrada, f"banco:{entrada_id}")
    salida.value = _etiqueta_para(salida, f"on-chain:{salida_id}")

    assert entrada.value == f"banco:{entrada_id}"
    assert salida.value == f"on-chain:{salida_id}"
    _sin_aviso_de_formulario(viewer)

    _campo(viewer, "Nota").value = "Del desplegable"
    _boton(viewer, "Guardar enlace").click()

    session.expire_all()
    enlaces = session.scalars(select(TransferLink)).all()
    assert len(enlaces) == 1
    link = TransferLinkService(session, settings).get_link(enlaces[0].id)
    assert {leg["source_kind"]: leg["source_id"] for leg in link["legs"]} == {
        "bank": entrada_id,
        "chain": salida_id,
    }
    assert link["profit_eur"] == Decimal("0.00")
    assert "Enlace registrado." in _aviso(viewer, "cm-banner-ok")
    assert entrada.value == "" and salida.value == ""
    assert f"banco:{entrada_id}" not in _ids(entrada.options)
    assert f"on-chain:{salida_id}" not in _ids(salida.options)


def test_escribir_id_fuera_de_las_opciones_no_avisa_y_guarda(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 2: un id válido fuera de los 10 más recientes se escribe a mano y se guarda."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    antiguo = efectivo(
        session, dia=JUNIO_10 - timedelta(days=1), importe="40.00", direccion="incoming"
    )
    for n in range(11):
        banco(
            session,
            dia=JUNIO_10 + timedelta(days=n),
            importe=f"{30 + n}.00",
            direccion="incoming",
        )
    cachear_tipo(session, JUNIO_10, "1.08")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="108",
        direccion="outgoing",
    )
    session.commit()
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    caja_salida = _combobox(viewer, "Salida")
    assert f"efectivo:{antiguo.id}" not in _ids(entrada.options)

    entrada.value = f"efectivo:{antiguo.id}"
    caja_salida.value = _etiqueta_para(caja_salida, f"on-chain:{salida.id}")
    _sin_aviso_de_formulario(viewer)

    _boton(viewer, "Guardar enlace").click()

    session.expire_all()
    enlaces = session.scalars(select(TransferLink)).all()
    assert len(enlaces) == 1
    link = TransferLinkService(session, settings).get_link(enlaces[0].id)
    assert {leg["source_kind"]: leg["source_id"] for leg in link["legs"]} == {
        "cash": antiguo.id,
        "chain": salida.id,
    }
    assert "Enlace registrado." in _aviso(viewer, "cm-banner-ok")


def test_numero_ambiguo_no_muestra_bloque_previo_y_se_resuelve_al_guardar(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 3: teclear el número no dispara nada; guardar ofrece los ids completos y desambigua."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    banco_tx = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    efectivo_mov = efectivo(session, dia=JUNIO_10, importe="50.00", direccion="incoming")
    cachear_tipo(session, JUNIO_10, "1.08")
    salida = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="108",
        direccion="outgoing",
    )
    session.commit()
    numero = banco_tx.id
    assert efectivo_mov.id == numero
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    caja_salida = _combobox(viewer, "Salida")

    entrada.value = str(numero)
    caja_salida.value = _etiqueta_para(caja_salida, f"on-chain:{salida.id}")
    _sin_aviso_de_formulario(viewer)

    _boton(viewer, "Guardar enlace").click()

    aviso = _aviso(viewer, "cm-banner-error")
    assert "coincide con varios movimientos" in aviso
    assert f"banco:{numero}" in aviso and f"efectivo:{numero}" in aviso
    assert session.scalars(select(TransferLink)).all() == []

    entrada.value = f"banco:{numero}"
    _boton(viewer, "Guardar enlace").click()

    session.expire_all()
    enlaces = session.scalars(select(TransferLink)).all()
    assert len(enlaces) == 1
    link = TransferLinkService(session, settings).get_link(enlaces[0].id)
    assert {leg["source_kind"]: leg["source_id"] for leg in link["legs"]} == {
        "bank": numero,
        "chain": salida.id,
    }


@pytest.mark.parametrize("texto", ["desconocido:1", "banco:", "banco:0", "0", "abc"])
def test_texto_invalido_no_avisa_al_teclear_y_avisa_saneado_al_guardar(
    session: Session, settings: Settings, instalar_tipos: Any, texto: str
) -> None:
    """CB-06: prefijo desconocido, id sin número o número no positivo no escriben nada."""
    _entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")

    entrada.value = texto
    _combobox(viewer, "Salida").value = f"on-chain:{salida_id}"
    _sin_aviso_de_formulario(viewer)

    _boton(viewer, "Guardar enlace").click()

    aviso = _aviso(viewer, "cm-banner-error")
    assert "Error al guardar el enlace:" in aviso
    assert "escriba un id válido o elija una opción del desplegable" in aviso
    assert "100,00" not in aviso and "Movimiento de prueba" not in aviso
    assert session.scalars(select(TransferLink)).all() == []


def test_id_con_prefijo_fuera_de_candidatos_rechaza_al_guardar(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-07: un id ya enlazado muestra el error de dominio de siempre sin estado pendiente."""
    entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    TransferLinkService(session, settings).create_link(
        enlace(
            entrada=movimiento_enlace("bank", entrada_id),
            salida=movimiento_enlace("chain", salida_id),
        )
    )
    session.commit()
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    salida = _combobox(viewer, "Salida")

    entrada.value = f"banco:{entrada_id}"
    salida.value = f"on-chain:{salida_id}"
    _boton(viewer, "Guardar enlace").click()

    assert "ya está en otro enlace activo" in _aviso(viewer, "cm-banner-error")
    assert len(session.scalars(select(TransferLink)).all()) == 1
    assert _boton(viewer, "Guardar enlace").description == "Guardar enlace"
    assert entrada.value == f"banco:{entrada_id}"
    assert salida.value == f"on-chain:{salida_id}"


def test_numero_suelto_unico_se_resuelve_y_guarda(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-58: un número único entre los candidatos del lado resuelve al guardar, sin avisos previos."""
    entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _combobox(viewer, "Entrada").value = str(entrada_id)
    _combobox(viewer, "Salida").value = str(salida_id)
    _sin_aviso_de_formulario(viewer)

    _boton(viewer, "Guardar enlace").click()

    session.expire_all()
    enlaces = session.scalars(select(TransferLink)).all()
    assert len(enlaces) == 1
    link = TransferLinkService(session, settings).get_link(enlaces[0].id)
    assert {leg["source_kind"]: leg["source_id"] for leg in link["legs"]} == {
        "bank": entrada_id,
        "chain": salida_id,
    }


def test_numero_suelto_sin_coincidencia_no_escribe_nada(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-08: un número sin coincidencia entre los candidatos queda sin resolución al guardar."""
    _entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    _combobox(viewer, "Entrada").value = "999999"
    _combobox(viewer, "Salida").value = f"on-chain:{salida_id}"
    _sin_aviso_de_formulario(viewer)

    _boton(viewer, "Guardar enlace").click()

    assert "escriba un id válido o elija una opción del desplegable" in _aviso(
        viewer, "cm-banner-error"
    )
    assert session.scalars(select(TransferLink)).all() == []


def test_candidato_sin_tipo_muestra_sin_tipo_y_alta_lo_rechaza(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 4: la opción «sin tipo» no sale a la red ni escribe tipos; guardar rechaza."""
    instalar_tipos({})
    entrada = banco(session, dia=JUNIO_10, importe="100.00", direccion="incoming")
    sin_tipo = cadena(
        session,
        cartera(session),
        code="USDC_BASE",
        dia=JUNIO_10,
        importe="100",
        direccion="outgoing",
    )
    session.commit()
    antes = session.scalars(select(ExchangeRate)).all()
    viewer = build_accounts_hub(settings)

    assert _etiqueta_para(_combobox(viewer, "Salida"), f"on-chain:{sin_tipo.id}").endswith(
        " · sin tipo"
    )
    assert session.scalars(select(ExchangeRate)).all() == antes

    _combobox(viewer, "Entrada").value = f"banco:{entrada.id}"
    _combobox(viewer, "Salida").value = f"on-chain:{sin_tipo.id}"
    _boton(viewer, "Guardar enlace").click()

    assert "Sin tipo EUR/USD" in _aviso(viewer, "cm-banner-error")
    assert session.scalars(select(TransferLink)).all() == []
    assert session.scalars(select(ExchangeRate)).all() == antes


def test_alias_con_html_y_separador_se_escapa_sin_confundir_el_id(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-10: el alias se escapa en la opción y la extracción toma solo lo anterior al primer « · »."""
    instalar_tipos({JUNIO_10: ("1.08", JUNIO_10)})
    wallet = cartera(session)
    wallet.alias = "<b>Ana</b> · 46"
    wallet_tx = cadena(
        session, wallet, code="USDC_BASE", dia=JUNIO_10, importe="108", direccion="incoming"
    )
    cachear_tipo(session, JUNIO_10, "1.08")
    session.commit()
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")

    etiqueta = _etiqueta_para(entrada, f"on-chain:{wallet_tx.id}")
    assert "&lt;b&gt;Ana&lt;/b&gt; · 46 · 100,00 EUR" in etiqueta
    assert "<b>Ana</b>" not in etiqueta
    assert "<b>Ana</b>" not in _html(viewer)

    entrada.value = etiqueta

    assert entrada.value == f"on-chain:{wallet_tx.id}"


def test_desaparecen_tablas_de_recomendados_y_bloques_de_coincidencias(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-58: sin tabla de recomendados con botón por fila ni bloques de coincidencias previos."""
    _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)

    _sin_aviso_de_formulario(viewer)
    assert not any(
        isinstance(w, widgets.Button)
        and re.fullmatch(r"(banco|efectivo|on-chain):[0-9]+", w.description)
        for w in _recorrer(viewer)
    )


def test_alta_escribiendo_ids_con_prefijo_guarda_y_valora(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-58 y escenario 1: escribir «banco:3» y «on-chain:46» crea el enlace con la valoración."""
    entrada_id, salida_id = _pliegos_validos(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    entrada = _combobox(viewer, "Entrada")
    salida = _combobox(viewer, "Salida")
    entrada.value = f"banco:{entrada_id}"
    salida.value = f"on-chain:{salida_id}"

    _boton(viewer, "Guardar enlace").click()

    session.expire_all()
    enlaces = session.scalars(select(TransferLink)).all()
    assert len(enlaces) == 1
    link = TransferLinkService(session, settings).get_link(enlaces[0].id)
    assert {leg["source_kind"]: leg["source_id"] for leg in link["legs"]} == {
        "bank": entrada_id,
        "chain": salida_id,
    }
    assert link["profit_eur"] == Decimal("0.00")
    assert entrada.value == ""
    assert salida.value == ""
    assert f"banco:{entrada_id}" not in _ids(entrada.options)
    assert f"on-chain:{salida_id}" not in _ids(salida.options)


def test_corregir_carga_la_nota_y_los_ids_completos_en_los_combobox(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-56: corregir carga la nota y los ids completos en los combobox; guardar los limpia."""
    primero, _segundo = _dos_enlaces(session, settings, instalar_tipos)
    viewer = build_accounts_hub(settings)
    legs = {
        leg["side"]: f"{accounts_hub._SOURCE_LABEL[leg['source_kind']]}:{leg['source_id']}"
        for leg in TransferLinkService(session, settings).get_link(primero)["legs"]
    }
    _boton_de_fila(_rejilla(viewer), primero).click()
    _boton(viewer, "Corregir seleccionado").click()
    entrada = _combobox(viewer, "Entrada")
    salida = _combobox(viewer, "Salida")

    assert _campo(viewer, "Nota").value == "Nota 100.00"
    assert entrada.value == legs["incoming"]
    assert salida.value == legs["outgoing"]
    assert " · " not in entrada.value
    assert _boton(viewer, "Guardar corrección").description == "Guardar corrección"

    _campo(viewer, "Nota").value = "Nota corregida con ids"
    _boton(viewer, "Guardar corrección").click()

    session.expire_all()
    assert (
        TransferLinkService(session, settings).get_link(primero)["notes"]
        == "Nota corregida con ids"
    )
    assert _boton(viewer, "Guardar enlace").description == "Guardar enlace"
    assert entrada.value == ""
    assert salida.value == ""
