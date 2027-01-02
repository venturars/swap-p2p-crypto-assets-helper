"""Explorador de carteras propias: saldos, valor en EUR, transacciones, detalle y actividad.

Solo presenta los diccionarios que devuelve ``WalletService`` y ``WalletRegistryService``. No
importa modelos ni Web3. Solo el botón «Sincronizar cartera» consulta el RPC, a través de
``WalletService.sync_wallet``; el resto del explorador lee la base local.
"""

from __future__ import annotations

import asyncio
import html
import math
import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.fx_conciliation import FxConciliationService
from crypto_manager.operations.schemas import WalletTransactionFilter
from crypto_manager.operations.service import WalletService
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui.clipboard import copy_text
from crypto_manager.ui.errors import error_message, mask_urls
from crypto_manager.ui.formatting import format_eur, format_number
from crypto_manager.ui.theme import (
    CELL_LAYOUT,
    FILTER_FIELD_CLASS,
    FILTER_GROUP_CLASS,
    FILTER_ROW_CLASS,
    JOIN_ACTIVE_CLASS,
    JOIN_CLASS,
    JOIN_ITEM_CLASS,
    LINK_CLASS,
    ROW_SELECTED_CLASS,
    button_style,
    empty_state,
    field_style,
    header,
    section_card,
    status_banner,
    style_tag,
    table_html,
)

_ADDRESS_PATTERN = re.compile(r"0x[0-9a-fA-F]{40}")

_STATUS_LABELS = {
    "completed": "completada",
    "failed": "fallida",
    "running": "en curso",
    "not_run": "no ejecutada",
    "cancelled": "cancelada",
}
_KIND_LABELS = {"externa": "externa", "interna": "interna entre carteras propias"}
_SORT_OPTIONS = [("Tiempo", "time"), ("Moneda", "asset"), ("Red", "network")]
_PERIOD_OPTIONS = [("Día", "day"), ("Semana", "week"), ("Mes", "month"), ("Año", "year")]
PAGE_SIZE = 10
# Números de página visibles a la vez en la paginación; el resto se alcanza con «« y »».
_PAGE_WINDOW = 5
# Campos de filtro: ancho común para que las filas alineen; la etiqueta fija ``field_style()``.
_FILTER_FIELD_LAYOUT = widgets.Layout(width="300px")


def _esc(value: Any) -> str:
    """Escapa cualquier valor procedente de la base antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _abbrev(address: str | None) -> str:
    """Abrevia una dirección o hash: primeros 6 y últimos 4 caracteres."""
    if not address:
        return "sin dirección"
    if len(address) <= 12:
        return address
    return f"{address[:6]}…{address[-4:]}"


def _abbreviate_addresses(text: str) -> str:
    """Sustituye cada dirección completa de un texto por su forma abreviada."""
    return _ADDRESS_PATTERN.sub(lambda match: _abbrev(match.group(0)), text)


def _num(value: Decimal | int | None) -> str:
    """Importe en formato español: punto de millar y coma decimal; «sin valor» si falta."""
    return "sin valor" if value is None else format_number(value)


def _eur(value: Decimal | None) -> str:
    """Valor en EUR con su unidad, o «sin valor» si no hay tipo o la moneda no se valora."""
    return "sin valor" if value is None else f"{format_eur(value)} EUR"


def _when(value: datetime | None) -> str:
    """Fecha ya convertida a la zona de visualización por el servicio."""
    return "—" if value is None else value.strftime("%Y-%m-%d %H:%M")


def _block(number: int | None) -> str:
    return "—" if number is None else str(number)


def _hash_html(tx_hash: str | None, url: str | None, abbreviate: bool) -> str:
    """Hash como enlace al scanner de la red, en pestaña nueva; sin URL, texto plano."""
    text = _abbrev(tx_hash) if abbreviate else (tx_hash or "sin hash")
    if not url:
        return _esc(text)
    return (
        f'<a href="{html.escape(url, quote=True)}" target="_blank" '
        f'rel="noopener noreferrer">{_esc(text)}</a>'
    )


def _row(cells: list[Any]) -> str:
    """Fila HTML con cada celda escapada."""
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _error_text(exc_or_text: Any) -> str:
    """Texto de error saneado: sin URLs ni credenciales y con direcciones abreviadas."""
    text = error_message(exc_or_text) if isinstance(exc_or_text, Exception) else str(exc_or_text)
    return _abbreviate_addresses(mask_urls(text))


def render_wallet_summary(summary: dict[str, Any]) -> str:
    """Cabecera, saldos por red y moneda, valor en EUR, actividad y sincronización de una cartera.

    Sin movimientos confirmados muestra un aviso, el número de transacciones (cero) y ninguna
    cifra de saldo ni de valor.
    """
    wallet = summary["wallet"]
    title = wallet["alias"] or "Cartera sin alias"
    networks = ", ".join(wallet["networks"]) or "—"
    parts = [
        header(
            title,
            f"Redes: {networks} · Dirección: {_abbrev(wallet['display_address'])}",
        )
    ]

    if not summary["has_movements"]:
        parts.append(
            status_banner("La cartera no tiene movimientos confirmados sincronizados.", "warning")
        )
        parts.append(f"<p>Transacciones confirmadas: {_esc(summary['transaction_count'])}</p>")
    else:
        negativos = [a for net in summary["by_network"] for a in net["assets"] if a["saldo"] < 0]
        if negativos:
            parts.append(
                status_banner(
                    "Historial incompleto: hay saldos que darían negativo y se muestran en 0. "
                    "Rebobina el punto de control de la red y sincronízala de nuevo desde el inicio.",
                    "warning",
                )
            )
        eur_total = summary["eur_total"]
        if eur_total is not None and eur_total < 0:
            eur_total = Decimal(0)
        parts.append(
            f"<p>Transacciones confirmadas: {_esc(summary['transaction_count'])} · "
            f"Valor total en EUR: {_esc(_eur(eur_total))}</p>"
        )
        balance_rows = []
        for net in summary["by_network"]:
            for a in net["assets"]:
                saldo = max(a["saldo"], Decimal(0))
                eur_value = a["eur_value"]
                if eur_value is not None and eur_value < 0:
                    eur_value = Decimal(0)
                balance_rows.append(
                    _row(
                        [
                            net["network"],
                            a["asset"],
                            _num(a["entradas"]),
                            _num(a["salidas"]),
                            _num(saldo),
                            _eur(eur_value),
                        ]
                    )
                )
        fx_rate = summary["eur_rate"]
        if fx_rate is not None:
            origen = (
                f"Tipo EUR/USD {_esc(_num(fx_rate['rate']))} · {_esc(fx_rate['date'])} · "
                f"fuente {_esc(fx_rate['source'])}/{_esc(fx_rate['provider'])}"
            )
        else:
            origen = "Sin tipo EUR/USD de la fuente configurada: los saldos no se valoran en EUR."
        parts.append(
            section_card(
                "Saldos por red y moneda",
                (
                    f"<p>{origen}</p>"
                    + (
                        table_html(
                            ["Red", "Moneda", "Entradas", "Salidas", "Saldo", "Valor EUR"],
                            balance_rows,
                        )
                        if balance_rows
                        else "<p>Sin saldos por red.</p>"
                    )
                ),
            )
        )

    activity = summary["activity"]
    parts.append(
        section_card(
            "Actividad",
            f"<p>Primera: {_esc(_when(activity['first']))} · "
            f"Última: {_esc(_when(activity['last']))}</p>",
        )
    )
    parts.append(
        section_card(
            "Sincronización por red",
            "".join(_sync_block(sync) for sync in summary["last_syncs"]),
        )
    )
    return "".join(parts)


def _sync_block(sync: dict[str, Any]) -> str:
    """Estado de la última sincronización de una red; sin bloque si nunca se ejecutó."""
    status = str(sync["status"])
    if status == "not_run":
        text = "no ejecutada"
    else:
        text = (
            f"{_STATUS_LABELS.get(status, status)} · bloque final {_block(sync['end_block'])} · "
            f"{_when(sync['finished_at'])}"
        )
    line = f"<p>{_esc(sync['network'])}: {_esc(text)}</p>"
    if sync.get("error_summary"):
        line += f"<p>Último error: {_esc(_error_text(sync['error_summary']))}</p>"
    return line


_LIST_HEADERS = ["Fecha", "Red", "Moneda", "Importe", "Contraparte", "Hash"]


def _counterparty(row: dict[str, Any]) -> str | None:
    """Contraparte de la fila: destino si se envió, origen si se recibió."""
    return row["to_address"] if row["direction"] == "enviada" else row["from_address"]


def _transaction_cells(row: dict[str, Any]) -> list[str]:
    """Celdas de una transacción ya escapadas; direcciones y hash abreviados, hash como enlace."""
    return [
        _esc(_when(row["occurred_at"])),
        _esc(row["network"]),
        _esc(row["asset"]),
        _esc(_num(row["amount"])),
        _esc(_abbrev(_counterparty(row))),
        _hash_html(row["tx_hash"], row.get("explorer_tx_url"), True),
    ]


def render_transactions(rows: list[dict[str, Any]]) -> str:
    """Una página de transacciones en HTML: direcciones y hash abreviados, sin botones de copia.

    No muestra columna de tipo ni de sentido. La lista interactiva usa ``_transaction_widgets``.
    """
    if not rows:
        return empty_state("No hay transacciones que cumplan los criterios.")
    body = ["".join(f"<td>{cell}</td>" for cell in _transaction_cells(r)) for r in rows[:PAGE_SIZE]]
    return table_html(_LIST_HEADERS, body)


def _cell_html(valor_html: str) -> widgets.HTML:
    """Celda de texto ya escapado; mismo reparto de ancho que las celdas con botón."""
    celda = widgets.HTML(value=f'<div class="cm-cell">{valor_html}</div>', layout=CELL_LAYOUT)
    return celda


def _cell_widget(widget: widgets.Widget) -> widgets.HBox:
    """Celda que envuelve un widget interactivo con el mismo reparto de ancho que el texto."""
    celda = widgets.HBox([widget], layout=CELL_LAYOUT)
    celda.add_class("cm-cell")
    return celda


def _clickable_value(texto: str, disabled: bool, on_click: Callable[[], None]) -> widgets.Button:
    """Valor subrayado y clicable: el texto visible es la forma corta, el clic copia el completo."""
    boton = widgets.Button(
        description=texto, disabled=disabled, layout=widgets.Layout(width="auto")
    )
    boton.add_class(LINK_CLASS)
    boton.on_click(lambda _b: on_click())
    return boton


def _transaction_widgets(
    rows: list[dict[str, Any]],
    copy_counterparty: Callable[[dict[str, Any]], None],
    selected: int | None,
    on_select: Callable[[int], None],
) -> list[widgets.Widget]:
    """Filas de la página: cada una lleva su control de selección y resalta la elegida.

    Al pulsar el control, la fila se marca con el resaltado del tema y se actualiza el detalle;
    seleccionar no copia ni abre nada. La Contraparte sigue siendo un valor clicable que copia
    la dirección completa y el Hash conserva su enlace al scanner.
    """
    if not rows:
        return [widgets.HTML(value=empty_state("No hay transacciones que cumplan los criterios."))]
    fila_layout = widgets.Layout(width="100%", align_items="center")
    # La primera celda de la cabecera queda vacía: ahí va el control de selección de cada fila.
    head_cells = [_cell_html(""), *[_cell_html(_esc(h)) for h in _LIST_HEADERS]]
    head = widgets.HBox(head_cells, layout=fila_layout)
    head.add_class("cm-row")
    head.add_class("cm-row-head")
    head.add_class("cm-list-head")
    children: list[widgets.Widget] = [head]
    for row in rows[:PAGE_SIZE]:
        counterparty = _counterparty(row)
        contraparte = _clickable_value(
            _abbrev(counterparty),
            disabled=not counterparty,
            on_click=lambda r=row: copy_counterparty(r),
        )
        cells = [_cell_html(c) for c in _transaction_cells(row)]
        # La celda de Contraparte se sustituye por el valor clicable.
        cells[_LIST_HEADERS.index("Contraparte")] = _cell_widget(contraparte)
        tx_id = row["id"]
        is_selected = tx_id == selected
        seleccion = widgets.Button(
            description="Seleccionado" if is_selected else "Seleccionar",
            tooltip="Ver el detalle de esta transacción",
            style=button_style("selected" if is_selected else "neutral"),
            layout=widgets.Layout(width="auto"),
        )
        seleccion.on_click(lambda _b, tid=tx_id: on_select(tid))
        fila = widgets.HBox([_cell_widget(seleccion), *cells], layout=fila_layout)
        fila.add_class("cm-row")
        if is_selected:
            fila.add_class(ROW_SELECTED_CLASS)
        children.append(fila)
    return children


def _detail_line(etiqueta: str, valor: widgets.Widget) -> widgets.HBox:
    """Fila «etiqueta | valor» del detalle."""
    fila = widgets.HBox(
        [_cell_html(_esc(etiqueta)), _cell_widget(valor)],
        layout=widgets.Layout(width="100%", align_items="center"),
    )
    fila.add_class("cm-row")
    return fila


def _transaction_detail(
    row: dict[str, Any], copy_value: Callable[[str | None, str], None]
) -> widgets.VBox:
    """Detalle de una transacción: Origen y Destino copian el valor completo al pulsarlos.

    El Hash mantiene el enlace al scanner y añade una acción compacta de copia en la misma celda.
    """
    # Forma abreviada como enlace; la URL del scanner queda completa en el href.
    hash_html = _hash_html(row["tx_hash"], row.get("explorer_tx_url"), True)
    copiar_hash = widgets.Button(
        description="⧉",
        tooltip="Copiar hash completo",
        disabled=not row["tx_hash"],
        layout=widgets.Layout(width="auto", margin="0 0 0 8px"),
    )
    copiar_hash.add_class(LINK_CLASS)
    copiar_hash.on_click(lambda _b: copy_value(row["tx_hash"], "hash"))
    hash_box = widgets.HBox(
        [widgets.HTML(value=hash_html), copiar_hash],
        layout=widgets.Layout(align_items="center", min_width="0", max_width="100%"),
    )

    def _direccion(campo: str, etiqueta: str) -> widgets.Widget:
        valor = row[campo]
        if not valor:
            return widgets.HTML(value=_esc("—"))
        return _clickable_value(valor, disabled=False, on_click=lambda: copy_value(valor, etiqueta))

    lineas = [
        _detail_line("Hash", hash_box),
        _detail_line("Fecha y hora", widgets.HTML(value=_esc(_when(row["occurred_at"])))),
        _detail_line("Red", widgets.HTML(value=_esc(row["network"]))),
        _detail_line("Moneda", widgets.HTML(value=_esc(row["asset"]))),
        _detail_line("Importe", widgets.HTML(value=_esc(_num(row["amount"])))),
        _detail_line("Origen", _direccion("from_address", "origen")),
        _detail_line("Destino", _direccion("to_address", "destino")),
        _detail_line("Sentido desde la cartera", widgets.HTML(value=_esc(row["direction"]))),
        _detail_line("Tipo", widgets.HTML(value=_esc(_KIND_LABELS.get(row["kind"], row["kind"])))),
    ]
    titulo = widgets.HTML(
        value=f'<div class="cm-card-title">{_esc("Detalle de la transacción")}</div>'
    )
    caja = widgets.VBox([titulo, *lineas])
    caja.add_class("cm-card")
    return caja


def _filter_row(*controls: widgets.Widget, campos: bool = True) -> widgets.HBox:
    """Fila de filtros alineada; con ``campos`` marca cada control con la clase de campo del tema."""
    if campos:
        for control in controls:
            control.add_class(FILTER_FIELD_CLASS)
    fila = widgets.HBox(list(controls))
    fila.add_class(FILTER_ROW_CLASS)
    return fila


def render_volume(rows: list[dict[str, Any]]) -> str:
    """Entradas, salidas y neto por moneda y periodo, en la unidad de la moneda."""
    if not rows:
        return empty_state("Sin movimientos en este periodo.")
    return table_html(
        ["Periodo", "Moneda", "Entradas", "Salidas", "Neto"],
        [
            _row(
                [
                    r["period_start"].isoformat(),
                    r["asset"],
                    _num(r["entradas"]),
                    _num(r["salidas"]),
                    _num(r["neto"]),
                ]
            )
            for r in rows
        ],
    )


def _estado_snapshot(snapshot: dict[str, Any]) -> str:
    """Frase de estado con las cifras reales del snapshot; lo que falta se omite.

    Solo red, posición, bloques y lotes derivados: sin estimaciones de tiempo ni cifras
    que el servicio no emita. El texto es plano; ``status_banner`` lo escapa al pintarlo.
    """
    partes: list[str] = []
    nombre = snapshot.get("network")
    if nombre:
        partes.append(f"red {nombre}")
    posicion = snapshot.get("network_position")
    total = snapshot.get("networks_total")
    if posicion is not None and total is not None:
        partes.append(f"red {posicion} de {total}")
    completado = snapshot.get("last_completed_block")
    if completado is not None:
        partes.append(f"bloque completado {completado}")
    objetivo = snapshot.get("target_block")
    if objetivo is not None:
        partes.append(f"objetivo {objetivo}")
    lote = snapshot.get("batch_size")
    if objetivo is not None and completado is not None and lote:
        restantes = max(math.ceil((objetivo - completado) / lote), 0)
        partes.append(f"lotes restantes: {restantes}")
    return " · ".join(partes)


def render_sync_result(results: list[dict[str, Any]]) -> str:
    """Resume la lista que devuelve ``WalletService.sync_wallet``: una línea por red.

    Una lista vacía (cartera sin redes) se indica como aviso. Un error de la ejecución se
    muestra saneado y con las direcciones abreviadas.
    """
    if not results:
        return "<p>La cartera no tiene redes para sincronizar.</p>"
    return "".join(_render_network_sync(result) for result in results)


def _render_network_sync(result: dict[str, Any]) -> str:
    """Estado, bloques y recuentos de la sincronización de una cartera en una red."""
    status = str(result["status"])
    lines = [
        f"<p><strong>Sincronización {_esc(_STATUS_LABELS.get(status, status))}</strong> "
        f"· red {_esc(result['network'])} · chain_id {_esc(result['chain_id'])}</p>",
        f"<p>Bloques: {_esc(_block(result['start_block']))} a {_esc(_block(result['end_block']))}"
        f" · Insertados: {_esc(result['records_inserted'])}"
        f" · Omitidos: {_esc(result['records_skipped'])}</p>",
    ]
    if result.get("error_summary"):
        lines.append(f"<p>Error: {_esc(_error_text(result['error_summary']))}</p>")
    return "".join(lines)


def render_fx_missing(rows: list[dict[str, Any]]) -> str:
    """Movimientos de stablecoin sin tipo EUR/USD para su fecha: fecha, red, activo e importe."""
    if not rows:
        return empty_state("No hay movimientos de stablecoin sin tipo EUR/USD.")
    body = [
        _row(
            [
                row["local_date"].isoformat(),
                row["network"] or f"chain {row['chain_id']}",
                row["asset_code"],
                _num(row["amount"]),
            ]
        )
        for row in rows
    ]
    return table_html(["Fecha", "Red", "Activo", "Importe"], body)


def render_error(exc: Exception, action: str = "cargar la cartera") -> str:
    """Muestra el error saneado: sin credenciales y con las direcciones abreviadas.

    ``action`` nombra lo que fallaba, por ejemplo «sincronizar la cartera».
    """
    return f"<p><strong>Error al {_esc(action)}:</strong> {_esc(_error_text(exc))}</p>"


def _wallet_label(wallet: dict[str, Any]) -> str:
    name = wallet["alias"] or "Sin alias"
    networks = ", ".join(wallet["networks"]) or "sin redes"
    return f"{name} · {networks} · {_abbrev(wallet['display_address'])}"


def _parse_date(text: str, field: str) -> date | None:
    value = text.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(
            f"{field}: fecha no válida, use AAAA-MM-DD", code="FILTRO_NO_VALIDO"
        ) from exc


def _parse_amount(text: str) -> Decimal | None:
    value = text.strip()
    if not value:
        return None
    try:
        # La coma decimal española se normaliza a punto antes de construir el Decimal.
        amount = Decimal(value.replace(",", "."))
    except InvalidOperation as exc:
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO") from exc
    if not amount.is_finite():
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO")
    return amount


def build_wallet_explorer(
    settings: Settings | None = None,
    sync_progress_interval: float = 30.0,
    main_dispatcher: Callable[[Callable[[], None]], None] | None = None,
) -> widgets.VBox:
    """Construye el explorador de la cartera elegida con sus controles.

    Cada cambio de cartera, sincronización o filtro vuelve a pedir datos al servicio. Un error
    se muestra saneado y no deja cifras parciales.

    «Sincronizar cartera» lanza el recorrido en un hilo de trabajo con sesión propia y
    devuelve enseguida; «Interrumpir» pide la cancelación cooperativa. El estado periódico
    y el resultado solo tocan los widgets a través de ``main_dispatcher`` (por defecto, el
    loop activo del kernel; sin loop y sin despachador, la ejecución es directa en el hilo
    llamador). ``sync_progress_interval`` fija los segundos entre refrecos de estado.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _service() -> Iterator[WalletService]:
        with Session(engine) as session:
            yield WalletService(session, settings)
            session.commit()

    @contextmanager
    def _fx_session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session
            session.commit()

    with _service() as service:
        wallets = service.own_wallets()

    if not wallets:
        return widgets.VBox(
            [
                style_tag(),
                widgets.HTML(
                    value="<h3>Explorador de carteras</h3>"
                    "<p>No hay carteras propias guardadas. Regístralas desde el cuaderno "
                    "de registro de carteras.</p>"
                ),
            ],
            layout={"padding": "8px"},
        )

    selector = widgets.Dropdown(
        options=[(_wallet_label(w), w["id"]) for w in wallets],
        value=wallets[0]["id"],
        description="Cartera",
    )
    network = widgets.Dropdown(options=[("Todas las redes", None)], description="Red")
    # Ancho al contenido y sin compresión en el HBox: el texto completo no se corta.
    sync_button = widgets.Button(
        description="Sincronizar cartera",
        icon="refresh",
        style=button_style("primary"),
        layout=widgets.Layout(width="auto", min_width="max-content", flex="0 0 auto"),
    )
    # Solo útil durante la ejecución: arranca oculta y deshabilitada junto al botón existente.
    # «Button» no tiene el trait «visible» en ipywidgets 8: se oculta con layout.display.
    cancel_button = widgets.Button(
        description="Interrumpir",
        icon="stop",
        style=button_style("danger"),
        layout=widgets.Layout(
            width="auto", min_width="max-content", flex="0 0 auto", display="none"
        ),
        disabled=True,
    )
    sync_view = widgets.HTML(value="")
    copy_button = widgets.Button(
        description="Copiar dirección",
        style=button_style("neutral"),
        layout=widgets.Layout(width="auto", min_width="max-content", flex="0 0 auto"),
    )
    copy_view = widgets.HTML(value="")
    summary_view = widgets.HTML(value="")

    fx_view = widgets.HTML(value="")
    fx_date = widgets.Text(description="Fecha", placeholder="AAAA-MM-DD")
    fx_rate = widgets.Text(description="EUR/USD", placeholder="p. ej. 1.0850")
    fx_save = widgets.Button(description="Guardar tipo", icon="save", style=button_style("primary"))
    fx_message = widgets.HTML(value="")
    fx_warning = widgets.HTML(value="")

    period = widgets.Dropdown(options=_PERIOD_OPTIONS, value="month", description="Periodo")
    volume_view = widgets.HTML(value="")
    volume_pagination_box = widgets.HBox(layout=widgets.Layout(width="auto", margin="8px 0 0 0"))
    volume_pagination_box.add_class(JOIN_CLASS)
    volume_page_view = widgets.HTML(value="")

    # Filtros con la regla de campo del tema: altura, borde y radio comunes, etiqueta uniforme.
    asset_filter = widgets.Dropdown(
        options=[("Todas las monedas", None)],
        description="Moneda",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    network_filter = widgets.Dropdown(
        options=[("Todas las redes", None)],
        description="Red",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    direction_filter = widgets.Dropdown(
        options=[("Todas", None), ("Recibidas", "recibida"), ("Enviadas", "enviada")],
        description="Sentido",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    address_text = widgets.Text(
        description="Dirección",
        placeholder="Completa o parcial",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    hash_text = widgets.Text(
        description="Hash",
        placeholder="Hash de transacción",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    amount_text = widgets.Text(
        description="Importe",
        placeholder="Importe exacto",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    date_from_text = widgets.Text(
        description="Desde",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    date_to_text = widgets.Text(
        description="Hasta",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    sort_by = widgets.Dropdown(
        options=_SORT_OPTIONS,
        value="time",
        description="Ordenar",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    sort_desc = widgets.Dropdown(
        options=[("Descendente", True), ("Ascendente", False)],
        value=True,
        description="Orden",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    apply_button = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    clear_button = widgets.Button(description="Limpiar", style=button_style("neutral"))
    # Cinco filas agrupadas por función (RF-04): selección, texto, fechas, orden y acciones.
    filters_box = widgets.VBox(
        [
            _filter_row(asset_filter, network_filter, direction_filter),
            _filter_row(address_text, hash_text, amount_text),
            _filter_row(date_from_text, date_to_text),
            _filter_row(sort_by, sort_desc),
            _filter_row(apply_button, clear_button, campos=False),
        ]
    )
    filters_box.add_class(FILTER_GROUP_CLASS)
    filter_view = widgets.HTML(value="")
    pagination_box = widgets.HBox(layout=widgets.Layout(width="auto", margin="8px 0 0 0"))
    pagination_box.add_class(JOIN_CLASS)
    page_view = widgets.HTML(value="")
    list_box = widgets.VBox()
    detail_view = widgets.VBox()
    tx_copy_view = widgets.HTML(value="")

    state: dict[str, Any] = {
        "rows": [],
        "page": 0,
        "selected": None,
        "volume_rows": [],
        "volume_page": 0,
        "summary": None,
        "refreshing": False,
        # Sincronización en segundo plano: el lock protege lo que escribe el hilo de trabajo.
        "sync_lock": threading.Lock(),
        "sync_en_curso": False,
        "sync_cancel": None,
        "sync_snapshot": None,
        "sync_resultado": None,
        "sync_error": None,
        "sync_timer": None,
    }

    def _show_detail(tx_id: int | None) -> None:
        row = next((r for r in state["rows"] if r["id"] == tx_id), None)
        detail_view.children = (
            [_transaction_detail(row, _copy_value)]
            if row is not None
            else [widgets.HTML(value=empty_state("Sin transacción."))]
        )

    def _pagination_buttons(pages: int, page_key: str = "page") -> list[widgets.Widget]:
        """Grupo «« números »» con la página actual resaltada y los extremos deshabilitados."""
        current = state[page_key]
        first = max(0, min(current - _PAGE_WINDOW // 2, pages - _PAGE_WINDOW))
        last = min(pages, first + _PAGE_WINDOW)
        prev_button = widgets.Button(
            description="«",
            tooltip="Anterior",
            disabled=current == 0,
            layout=widgets.Layout(width="auto"),
        )
        next_button = widgets.Button(
            description="»",
            tooltip="Siguiente",
            disabled=current >= pages - 1,
            layout=widgets.Layout(width="auto"),
        )
        prev_button.on_click(lambda _b: _go_to_page(current - 1, page_key))
        next_button.on_click(lambda _b: _go_to_page(current + 1, page_key))
        buttons: list[widgets.Widget] = [prev_button]
        for index in range(first, last):
            numero = widgets.Button(
                description=str(index + 1),
                tooltip=f"Página {format_number(index + 1)}",
                layout=widgets.Layout(width="auto"),
            )
            if index == current:
                numero.add_class(JOIN_ACTIVE_CLASS)
            numero.on_click(lambda _b, destino=index: _go_to_page(destino, page_key))
            buttons.append(numero)
        buttons.append(next_button)
        for boton in buttons:
            boton.add_class(JOIN_ITEM_CLASS)
        return buttons

    def _go_to_page(page: int, page_key: str = "page") -> None:
        state[page_key] = page
        if page_key == "page":
            _render_page()
        else:
            _render_volume_page()

    def _refresh_list() -> None:
        """Pinta la página actual con la fila elegida resaltada, su paginación y su detalle."""
        rows = state["rows"]
        pages = max(1, -(-len(rows) // PAGE_SIZE))
        state["page"] = min(max(state["page"], 0), pages - 1)
        start = state["page"] * PAGE_SIZE
        current = rows[start : start + PAGE_SIZE]
        if state["selected"] not in [r["id"] for r in current]:
            # CB-01: sin selección válida en la página, manda la primera fila (RF-03).
            state["selected"] = current[0]["id"] if current else None
        list_box.children = _transaction_widgets(
            current, _copy_counterparty, state["selected"], _select_tx
        )
        page_view.value = (
            f"<p>Página {format_number(state['page'] + 1)} de {format_number(pages)} · {format_number(len(rows))} transacciones</p>"
            if rows
            else ""
        )
        pagination_box.children = _pagination_buttons(pages) if rows else []
        _show_detail(state["selected"])

    def _render_page() -> None:
        """Pinta la página cargada desde su primera fila, o sin selección si está vacía."""
        state["selected"] = None
        _refresh_list()

    def _select_tx(tx_id: int) -> None:
        """Marca la fila pulsada, la resalta y muestra su detalle; no copia ni abre nada (CB-02)."""
        state["selected"] = tx_id
        _refresh_list()

    def _copy_value(value: str | None, label: str) -> None:
        """Copia un valor completo; la confirmación muestra solo la forma abreviada."""
        if not value:
            tx_copy_view.value = status_banner(f"No hay {label} que copiar.", "warning")
            return
        try:
            copy_text(value)
        except Exception as exc:
            tx_copy_view.value = render_error(exc, f"copiar el {label}")
            return
        tx_copy_view.value = status_banner(f"Copiado ({label}): {_abbrev(value)}", "ok")

    def _copy_counterparty(row: dict[str, Any]) -> None:
        _copy_value(_counterparty(row), "contraparte")

    def _apply_filters() -> None:
        """Aplica los filtros; si fallan, la lista anterior no cambia."""
        try:
            amount = _parse_amount(amount_text.value)
            flt = WalletTransactionFilter(
                asset=asset_filter.value,
                chain_id=network_filter.value,
                counterparty=address_text.value,
                tx_hash=hash_text.value,
                amount=amount,
                date_from=_parse_date(date_from_text.value, "Desde"),
                date_to=_parse_date(date_to_text.value, "Hasta"),
                direction=direction_filter.value,
            )
            with _service() as service:
                rows = service.wallet_transactions(
                    selector.value, flt, sort_by=sort_by.value, descending=sort_desc.value
                )
        except Exception as exc:
            filter_view.value = render_error(exc, "aplicar el filtro")
            return
        filter_view.value = ""
        state["rows"] = rows
        state["page"] = 0
        _render_page()

    def _render_volume_page() -> None:
        """Pinta la página actual del volumen; cada página muestra como máximo PAGE_SIZE filas."""
        rows = state["volume_rows"]
        pages = max(1, -(-len(rows) // PAGE_SIZE))
        state["volume_page"] = min(max(state["volume_page"], 0), pages - 1)
        start = state["volume_page"] * PAGE_SIZE
        volume_view.value = render_volume(rows[start : start + PAGE_SIZE])
        volume_page_view.value = (
            f"<p>Página {format_number(state['volume_page'] + 1)} de {format_number(pages)} · {format_number(len(rows))} filas</p>"
            if rows
            else ""
        )
        volume_pagination_box.children = _pagination_buttons(pages, "volume_page") if rows else []

    def _render_volume() -> None:
        try:
            with _service() as service:
                rows = service.wallet_volume(selector.value, period.value)
        except Exception as exc:
            state["volume_rows"] = []
            state["volume_page"] = 0
            volume_view.value = render_error(exc, "calcular el volumen")
            volume_page_view.value = ""
            volume_pagination_box.children = []
            return
        state["volume_rows"] = rows
        state["volume_page"] = 0
        _render_volume_page()

    def _refresh_filter_options() -> None:
        """Acopla las opciones de moneda y red para impedir combinaciones de otra cadena."""
        summary = state["summary"] or {}
        pares = {
            (n["chain_id"], a["asset"]) for n in summary.get("by_network", []) for a in n["assets"]
        }
        redes = summary.get("by_network", [])
        red_deseada = network_filter.value
        moneda_deseada = asset_filter.value
        state["refreshing"] = True
        try:
            monedas = sorted(
                {a for chain, a in pares if red_deseada is None or chain == red_deseada}
            )
            if moneda_deseada not in {None, *monedas}:
                moneda_deseada = None
            asset_filter.options = [("Todas las monedas", None), *((a, a) for a in monedas)]
            asset_filter.value = moneda_deseada

            redes_visibles = [
                n
                for n in redes
                if moneda_deseada is None or (n["chain_id"], moneda_deseada) in pares
            ]
            if red_deseada not in {None, *[n["chain_id"] for n in redes_visibles]}:
                red_deseada = None
            network_filter.options = [
                ("Todas las redes", None),
                *((n["network"], n["chain_id"]) for n in redes_visibles),
            ]
            network_filter.value = red_deseada
        finally:
            state["refreshing"] = False

    def _load_wallet(wallet_id: int) -> None:
        """Carga el resumen de la cartera y, con él, sus opciones, lista y volumen."""
        try:
            with _service() as service:
                summary = service.wallet_summary(wallet_id)
        except Exception as exc:
            summary_view.value = render_error(exc)
            list_box.children = []
            volume_view.value = ""
            detail_view.children = []
            state["rows"] = []
            state["page"] = 0
            state["volume_rows"] = []
            state["volume_page"] = 0
            state["summary"] = None
            page_view.value = ""
            volume_page_view.value = ""
            volume_pagination_box.children = []
            state["selected"] = None
            return
        summary_view.value = render_wallet_summary(summary)
        state["summary"] = summary
        net_options = [(n["network"], n["chain_id"]) for n in summary["last_syncs"]]
        network.options = [("Todas las redes", None), *net_options]
        _refresh_filter_options()
        _apply_filters()
        _render_volume()

    def _on_wallet(change: dict[str, Any]) -> None:
        if change["name"] == "value" and change["new"] is not None:
            sync_view.value = ""
            copy_view.value = ""
            _load_wallet(change["new"])

    def _pintar_estado() -> None:
        """Pinta el último snapshot en la vista. Se llama solo desde el hilo principal."""
        with state["sync_lock"]:
            snapshot = state["sync_snapshot"]
        if not state["sync_en_curso"] or snapshot is None:
            return
        frase = _estado_snapshot(snapshot)
        if frase:
            sync_view.value = status_banner(f"Sincronizando: {frase}", "ok")

    def _on_cancel(_button: widgets.Button) -> None:
        """Interrupción cooperativa: activa el evento; el cierre llega tras el lote en curso."""
        evento = state["sync_cancel"]
        if evento is None:
            return
        evento.set()
        cancel_button.disabled = True
        sync_view.value = status_banner(
            "Interrumpiendo tras confirmar el lote en curso…", "warning"
        )

    def _on_sync(_button: widgets.Button) -> None:
        """Lanza la sincronización en un hilo con sesión propia y devuelve enseguida.

        El hilo de trabajo solo escribe estado bajo el lock: los widgets se actualizan
        exclusivamente a través del despachador al hilo principal. Sin loop del kernel y
        sin despachador inyectado la ejecución es directa, caso de las pruebas sin kernel.
        """
        if state["sync_en_curso"]:
            return
        wallet_id = selector.value
        chain_id = network.value
        cancel_event = threading.Event()
        try:
            loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        # Con loop del kernel o despachador inyectable hay segundo plano; sin los dos, directa.
        en_segundo_plano = loop is not None or main_dispatcher is not None

        def al_principal(orden: Callable[[], None]) -> None:
            if main_dispatcher is not None:
                main_dispatcher(orden)
            elif loop is not None:
                loop.call_soon_threadsafe(orden)
            else:
                orden()

        def registrar(snapshot: dict[str, Any]) -> None:
            # Llamado desde el hilo de trabajo: guarda cifras, no toca widgets (RF-04).
            with state["sync_lock"]:
                state["sync_snapshot"] = snapshot

        def fin() -> None:
            # Última palabra del recorrido: se ejecuta solo en el hilo principal.
            timer = state["sync_timer"]
            if timer is not None:
                timer.cancel()
            state["sync_timer"] = None
            state["sync_en_curso"] = False
            state["sync_cancel"] = None
            with state["sync_lock"]:
                error = state["sync_error"]
                resultado = state["sync_resultado"]
                state["sync_snapshot"] = None
                state["sync_resultado"] = None
                state["sync_error"] = None
            cancel_button.layout.display = "none"
            cancel_button.disabled = True
            sync_button.disabled = False
            if error is not None:
                sync_view.value = render_error(error, "sincronizar la cartera")
            else:
                sync_view.value = render_sync_result(resultado or [])
            _load_wallet(selector.value)

        def trabajo() -> None:
            """Cuerpo del hilo de trabajo: su propia sesión, nunca widgets (RF-04)."""
            try:
                with _service() as service:
                    resultado = service.sync_wallet(
                        wallet_id, chain_id, progress=registrar, cancel_event=cancel_event
                    )
                with state["sync_lock"]:
                    state["sync_resultado"] = resultado
            except Exception as exc:
                with state["sync_lock"]:
                    state["sync_error"] = exc
            finally:
                al_principal(fin)

        def tick() -> None:
            if not state["sync_en_curso"] or loop is None:
                return
            _pintar_estado()
            state["sync_timer"] = loop.call_later(sync_progress_interval, tick)

        state["sync_cancel"] = cancel_event
        with state["sync_lock"]:
            state["sync_snapshot"] = None
            state["sync_resultado"] = None
            state["sync_error"] = None
        state["sync_en_curso"] = True
        sync_button.disabled = True
        cancel_button.layout.display = ""
        cancel_button.disabled = False
        sync_view.value = status_banner("Sincronizando la red…", "ok")
        if not en_segundo_plano:
            trabajo()
            return
        if loop is not None:
            state["sync_timer"] = loop.call_later(sync_progress_interval, tick)
        threading.Thread(target=trabajo, daemon=True, name="wallet-sync").start()

    def _on_copy(_button: widgets.Button) -> None:
        """Copia la dirección completa; la confirmación muestra solo la abreviada."""
        try:
            with Session(engine) as session:
                address = WalletRegistryService(session).get_wallet(selector.value)["address"]
            copy_text(address)
        except Exception as exc:
            copy_view.value = render_error(exc, "copiar la dirección")
            return
        copy_view.value = status_banner(f"Dirección copiada: {_abbrev(address)}", "ok")

    def _on_clear(_button: widgets.Button) -> None:
        asset_filter.value = None
        network_filter.value = None
        direction_filter.value = None
        address_text.value = ""
        hash_text.value = ""
        amount_text.value = ""
        date_from_text.value = ""
        date_to_text.value = ""
        sort_by.value = "time"
        sort_desc.value = True
        _apply_filters()

    def _refresh_fx() -> None:
        """Lista de movimientos sin tipo; la fecha del formulario es la primera de la lista.

        Si la fuente no responde para alguna fecha, el aviso lo dice y esos movimientos siguen en
        la lista sin tipo: no se inventa ninguno.
        """
        with _fx_session() as session:
            report = FxConciliationService(session, settings).missing_rate_report()
        rows = report["rows"]
        fx_view.value = render_fx_missing(rows)
        fx_date.value = rows[0]["local_date"].isoformat() if rows else ""
        fx_warning.value = (
            status_banner(
                "La fuente de tipos no respondió para "
                f"{', '.join(report['source_errors'])}: esos movimientos quedan sin tipo "
                "hasta que la fuente responda o fijes el tipo manual de su fecha.",
                "warning",
            )
            if report["source_errors"]
            else ""
        )

    def _on_save_rate(_button: widgets.Button) -> None:
        """Guarda el tipo manual de la fecha del formulario y refresca la lista (RF-49)."""
        try:
            fecha = _parse_date(fx_date.value, "Fecha")
            if fecha is None:
                raise DomainError("Fecha: indique una fecha AAAA-MM-DD", code="TIPO_NO_VALIDO")
            tipo = fx_rate.value.strip().replace(",", ".")
            with _fx_session() as session:
                FxConciliationService(session, settings).save_rate(fecha, tipo)
        except Exception as exc:
            fx_message.value = render_error(exc, "guardar el tipo")
            return
        fx_rate.value = ""
        fx_message.value = status_banner(f"Tipo guardado para el {fecha.isoformat()}.", "ok")
        try:
            _refresh_fx()
        except Exception as exc:
            fx_message.value = render_error(exc, "actualizar la conciliación de tipos")

    def _on_period(change: dict[str, Any]) -> None:
        if change["name"] == "value" and change["new"] is not None:
            _render_volume()

    def _on_filter_change(change: dict[str, Any]) -> None:
        if change["name"] == "value" and not state["refreshing"]:
            _refresh_filter_options()
            _apply_filters()

    selector.observe(_on_wallet, names="value")
    period.observe(_on_period, names="value")
    asset_filter.observe(_on_filter_change, names="value")
    network_filter.observe(_on_filter_change, names="value")
    sort_by.observe(lambda _c: _apply_filters(), names="value")
    sort_desc.observe(lambda _c: _apply_filters(), names="value")
    fx_save.on_click(_on_save_rate)
    sync_button.on_click(_on_sync)
    cancel_button.on_click(_on_cancel)
    copy_button.on_click(_on_copy)
    apply_button.on_click(lambda _b: _apply_filters())
    clear_button.on_click(_on_clear)

    _load_wallet(selector.value)
    try:
        _refresh_fx()
    except Exception as exc:
        fx_message.value = render_error(exc, "cargar la conciliación de tipos")
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(value=header("Explorador de carteras")),
            widgets.HBox(
                [selector, network, sync_button, cancel_button, copy_button],
                layout=widgets.Layout(flex_flow="row wrap", align_items="center"),
            ),
            sync_view,
            copy_view,
            summary_view,
            widgets.HTML(value="<h4>Volumen</h4>"),
            period,
            volume_view,
            volume_pagination_box,
            volume_page_view,
            widgets.HTML(value="<h4>Transacciones</h4>"),
            filters_box,
            filter_view,
            list_box,
            pagination_box,
            page_view,
            widgets.VBox(
                [detail_view, tx_copy_view],
                layout=widgets.Layout(margin="20px 0 0 0", padding="0 0 8px 0"),
            ),
            widgets.HTML(value="<h4>Conciliación de tipos</h4>"),
            fx_view,
            fx_warning,
            widgets.HBox([fx_date, fx_rate, fx_save]),
            fx_message,
        ],
        layout={"padding": "8px"},
    )


def show_wallet_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_wallet_explorer(settings)
