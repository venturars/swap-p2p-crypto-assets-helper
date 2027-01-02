"""Explorador bancario: AIS de solo lectura, resumen, movimientos y ficha del movimiento.

Solo presenta los diccionarios que devuelven ``BankSyncService`` y ``AccountingService``.
No importa modelos ni el cliente AIS. Muestra la fecha de la última sincronización AIS
correcta como aviso informativo; no bloquea ninguna acción.
"""

from __future__ import annotations

import html
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import AccountingService, BankSyncService
from crypto_manager.ui.errors import error_message, mask_urls
from crypto_manager.ui.formatting import format_number, format_sync_counters
from crypto_manager.ui.theme import (
    JOIN_ACTIVE_CLASS,
    JOIN_CLASS,
    JOIN_ITEM_CLASS,
    button_style,
    empty_state,
    header,
    status_banner,
    style_tag,
    table_html,
)
from crypto_manager.ui.threads import main_thread_dispatcher

_SORT_OPTIONS = [("Fecha", "date"), ("Importe", "amount"), ("Contraparte", "counterparty")]
_DIRECTION_OPTIONS = [
    ("Todos", None),
    ("Entradas", "incoming"),
    ("Salidas", "outgoing"),
]
_STATUS_OPTIONS = [("Todos", None), ("Completadas", "completed"), ("Pendientes", "pending")]
_LIST_HEADERS = [
    "Fecha",
    "Sentido",
    "Importe EUR",
    "Contraparte",
    "Descripción",
]
PAGE_SIZE = 10
_PAGE_WINDOW = 5


def _esc(value: Any) -> str:
    """Escapa cualquier valor procedente de la base antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _num(value: Decimal | int | None) -> str:
    """Importe en formato español: punto de millar y coma decimal; «sin valor» si falta."""
    return "sin valor" if value is None else format_number(value)


def _dash(value: Any) -> str:
    """Muestra «—» para un campo sin valor en la ficha."""
    return "—" if value is None or value == "" else str(value)


def _row(cells: list[Any]) -> str:
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _error_text(exc_or_text: Any) -> str:
    """Texto de error saneado, sin URLs, credenciales ni secretos."""
    text = error_message(exc_or_text) if isinstance(exc_or_text, Exception) else str(exc_or_text)
    return mask_urls(text)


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
    value = text.strip().replace(",", ".")
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO") from exc
    if not amount.is_finite():
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO")
    return amount


def render_sync_info(info: dict[str, Any]) -> str:
    """Aviso informativo con la fecha de la última sincronización AIS, sin cifras ni contrapartes."""
    kind = "ok" if info["last_sync_date"] is not None else "warning"
    return status_banner(info["message"], kind)


def render_transactions(rows: list[dict[str, Any]]) -> str:
    """Una página de movimientos bancarios en HTML."""
    if not rows:
        return empty_state("No hay movimientos bancarios que cumplan los criterios.")
    return table_html(
        _LIST_HEADERS,
        [
            _row(
                [
                    row["booking_date"].isoformat()
                    if isinstance(row["booking_date"], date)
                    else row["booking_date"],
                    "entrada" if row["direction"] == "incoming" else "salida",
                    _num(row["amount_eur"]),
                    row["counterparty_name"] or "—",
                    row["description"] or "—",
                ]
            )
            for row in rows[:PAGE_SIZE]
        ],
    )


_SUMMARY_TOTAL_HEADERS = ["Entradas EUR", "Salidas EUR", "Neto EUR", "Movimientos"]


def _summary_figures(item: dict[str, Any]) -> list[Any]:
    """Cifras de un resumen ya calculado por ``BankSyncService.summary``, sin sumar aquí."""
    return [
        _num(item["incoming"]),
        _num(item["outgoing"]),
        _num(item["net"]),
        item["count"],
    ]


def render_bank_summary(summary: dict[str, Any]) -> str:
    """Resumen agregado en HTML: solo la tabla de totales bajo «Resumen».

    Solo presenta lo que devuelve ``BankSyncService.summary``; no suma ni agrupa.
    """
    if summary["count"] == 0:
        return empty_state("No hay movimientos que resumir con estos filtros.")
    totals = table_html(_SUMMARY_TOTAL_HEADERS, [_row(_summary_figures(summary))])
    return f"<h4>Resumen</h4>{totals}"


def render_transaction_detail(row: dict[str, Any]) -> str:
    """Ficha compacta del movimiento: tarjeta con cuadrícula de pares etiqueta y valor."""
    fields = [
        ("Fecha de registro", _dash(row["booking_date"])),
        ("Fecha de valor", _dash(row["value_date"])),
        ("Sentido", "entrada" if row["direction"] == "incoming" else "salida"),
        ("Importe EUR", f"{_num(row['amount_eur'])} {row['currency']}"),
        ("Estado", _dash(row["status"])),
        ("Contraparte", _dash(row["counterparty_name"])),
        ("IBAN enmascarado", _dash(row["counterparty_iban_masked"])),
        ("Referencia", _dash(row["reference"])),
        ("Descripción", _dash(row["description"])),
        ("Clasificación", _dash(row["classification"])),
        ("Operación vinculada", _dash(row["operation_id"])),
    ]
    cells = "".join(
        f'<div class="cm-detail-label">{_esc(label)}</div>'
        f'<div class="cm-detail-value{" cm-detail-amount" if label == "Importe EUR" else ""}">'
        f"{_esc(value)}</div>"
        for label, value in fields
    )
    return f'<div class="cm-card"><div class="cm-detail">{cells}</div></div>'


def render_error(exc: Exception, action: str = "cargar la banca") -> str:
    """Error saneado en un banner; ``action`` nombra la operación que falló."""
    return status_banner(f"Error al {action}: {_error_text(exc)}", "error")


def _tx_label(row: dict[str, Any]) -> str:
    return (
        f"{row['booking_date']} · {'entrada' if row['direction'] == 'incoming' else 'salida'} · "
        f"{_num(row['amount_eur'])} EUR · {row['counterparty_name'] or 'sin contraparte'}"
    )


def build_bank_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el explorador bancario con AIS, resumen, filtros y ficha del movimiento.

    Cada acción abre su propia sesión y delega en los servicios; los errores se muestran
    saneados y no dejan cifras ni listas parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _service() -> Iterator[BankSyncService]:
        with Session(engine) as session:
            yield BankSyncService(session, settings)
            session.commit()

    sync_view = widgets.HTML(value="")
    balance_view = widgets.HTML(value="")

    btn_ais_status = widgets.Button(
        description="Estado AIS",
        style=button_style("neutral"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    btn_ais_auth = widgets.Button(
        description="Iniciar autorización",
        icon="link",
        style=button_style("primary"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    btn_sync = widgets.Button(
        description="Sincronizar",
        icon="refresh",
        style=button_style("primary"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    btn_ais_disconnect = widgets.Button(
        description="Revocar sesión",
        style=button_style("deactivate"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    ais_view = widgets.HTML(value="")

    direction_filter = widgets.Dropdown(options=_DIRECTION_OPTIONS, description="Sentido")
    status_filter = widgets.Dropdown(options=_STATUS_OPTIONS, description="Estado")
    text_filter = widgets.Text(description="Texto", placeholder="Contraparte, descripción…")
    date_from_text = widgets.Text(description="Desde", placeholder="AAAA-MM-DD")
    date_to_text = widgets.Text(description="Hasta", placeholder="AAAA-MM-DD")
    amount_text = widgets.Text(description="Importe", placeholder="Valor absoluto")
    sort_by = widgets.Dropdown(options=_SORT_OPTIONS, value="date", description="Ordenar")
    sort_desc = widgets.Dropdown(
        options=[("Descendente", True), ("Ascendente", False)], value=True, description="Orden"
    )
    btn_apply = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    btn_clear = widgets.Button(description="Limpiar", style=button_style("neutral"))
    filter_view = widgets.HTML(value="")
    pagination_box = widgets.HBox(layout=widgets.Layout(width="auto", margin="0 0 8px 0"))
    pagination_box.add_class(JOIN_CLASS)
    page_view = widgets.HTML(value="")
    summary_view = widgets.HTML(value="", layout=widgets.Layout(margin="0 0 16px 0"))
    list_view = widgets.HTML(value="")

    tx_select = widgets.Dropdown(options=[], description="Movimiento")
    detail_view = widgets.HTML(value="")
    state: dict[str, Any] = {"rows": [], "page": 0, "callback": None}

    def _pagination_buttons(pages: int) -> list[widgets.Widget]:
        current = state["page"]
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
        prev_button.on_click(lambda _b: _go_to_page(current - 1))
        next_button.on_click(lambda _b: _go_to_page(current + 1))
        buttons: list[widgets.Widget] = [prev_button]
        for index in range(first, last):
            numero = widgets.Button(
                description=str(index + 1),
                tooltip=f"Página {format_number(index + 1)}",
                layout=widgets.Layout(width="auto"),
            )
            if index == current:
                numero.add_class(JOIN_ACTIVE_CLASS)
            numero.on_click(lambda _b, destino=index: _go_to_page(destino))
            buttons.append(numero)
        buttons.append(next_button)
        for boton in buttons:
            boton.add_class(JOIN_ITEM_CLASS)
        return buttons

    def _go_to_page(page: int) -> None:
        state["page"] = page
        _render_page()

    def _show_detail(tx_id: int | None) -> None:
        row = next((r for r in state["rows"] if r["id"] == tx_id), None)
        detail_view.value = (
            render_transaction_detail(row)
            if row is not None
            else empty_state("Sin movimiento seleccionado.")
        )

    def _render_page() -> None:
        rows = state["rows"]
        pages = max(1, -(-len(rows) // PAGE_SIZE))
        state["page"] = min(max(state["page"], 0), pages - 1)
        start = state["page"] * PAGE_SIZE
        current = rows[start : start + PAGE_SIZE]
        list_view.value = render_transactions(current)
        page_view.value = (
            f"<p>Página {state['page'] + 1} de {pages} · {_esc(len(rows))} movimientos</p>"
            if rows
            else ""
        )
        pagination_box.children = _pagination_buttons(pages) if rows else []
        tx_select.options = [(_tx_label(r), r["id"]) for r in current]
        tx_select.value = current[0]["id"] if current else None
        _show_detail(tx_select.value)

    def _load_sync_info() -> None:
        """Recalcula el aviso de la última actualización AIS; no bloquea ninguna acción."""
        try:
            with _service() as service:
                info = service.last_sync_status()
            with Session(engine) as session:
                balance = AccountingService(session).dashboard_summary()["eur_revolut_balance"]
        except Exception as exc:
            sync_view.value = render_error(exc, "consultar la última actualización bancaria")
            return
        sync_view.value = render_sync_info(info)
        balance_view.value = f"<p><strong>Saldo Revolut EUR:</strong> {_esc(_num(balance))}</p>"

    def _clear_results() -> None:
        """Vacía resumen, lista, paginación y selector: no quedan cifras ni filas anteriores."""
        state["rows"] = []
        state["page"] = 0
        summary_view.value = ""
        list_view.value = ""
        page_view.value = ""
        pagination_box.children = []
        tx_select.options = []
        tx_select.value = None
        _show_detail(None)

    def _apply_filters() -> None:
        try:
            flt = BankTransactionFilter(
                direction=direction_filter.value,
                status=status_filter.value,
                text=text_filter.value,
                date_from=_parse_date(date_from_text.value, "Desde"),
                date_to=_parse_date(date_to_text.value, "Hasta"),
                amount=_parse_amount(amount_text.value),
            )
            with _service() as service:
                rows = service.list_transactions(
                    flt, sort_by=sort_by.value, descending=sort_desc.value
                )
                summary = service.summary(flt)
        except Exception as exc:
            filter_view.value = render_error(exc, "aplicar el filtro")
            _clear_results()
            return
        filter_view.value = ""
        summary_view.value = render_bank_summary(summary)
        state["rows"] = rows
        state["page"] = 0
        _render_page()

    def _refresh_all() -> None:
        _load_sync_info()
        _apply_filters()

    def _on_ais_status(_button: widgets.Button) -> None:
        try:
            with _service() as service:
                status = service.status()
            ais_view.value = status_banner(f"Estado AIS: {status}", "ok")
        except Exception as exc:
            ais_view.value = render_error(exc, "consultar el estado AIS")

    def _close_callback() -> None:
        """Cierra el servidor de retorno abierto, si lo hay, antes de abrir otro."""
        previous = state.get("callback")
        state["callback"] = None
        if previous is not None:
            previous.close()

    def _finish_local(callback: Any, timeout: float, en_principal: Any) -> None:
        """Espera el retorno en segundo plano y completa la autorización con el ``code``.

        Los widgets y ``_refresh_all`` se despachan al hilo principal del kernel. Un error del
        banco o el vencimiento del plazo no crean sesión; el titular puede volver a iniciarla.
        """

        def _publicar(contenido: str) -> None:
            def orden() -> None:
                ais_view.value = contenido
                _refresh_all()

            en_principal(orden)

        try:
            code = callback.wait_code(timeout)
            with _service() as service:
                result = service.complete_and_sync(code)
            _publicar(
                status_banner(
                    f"Autorización completada y sincronizada: {format_sync_counters(result['sync'])}",
                    "ok",
                )
            )
        except Exception as exc:
            _publicar(render_error(exc, "completar la autorización AIS"))
        finally:
            callback.close()
            if state.get("callback") is callback:
                state["callback"] = None

    def _on_ais_auth(_button: widgets.Button) -> None:
        _close_callback()
        try:
            with _service() as service:
                result = service.start_local_authorization()
        except Exception as exc:
            ais_view.value = render_error(exc, "iniciar la autorización AIS")
            _load_sync_info()
            return
        callback = result["callback"]
        state["callback"] = callback
        en_principal = main_thread_dispatcher()
        ais_view.value = (
            status_banner(
                "El navegador mostrará un aviso de certificado autofirmado la primera vez: "
                "acéptelo para completar el retorno.",
                "warning",
            )
            + status_banner(f"Abre esta URL para autorizar Revolut: {result.get('url')}", "ok")
            + status_banner(
                "Esperando el retorno local. Si no llega, vuelva a iniciar la autorización.",
                "ok",
            )
        )
        threading.Thread(
            target=_finish_local,
            args=(callback, result["timeout_seconds"], en_principal),
            name="bank-local-callback",
            daemon=True,
        ).start()

    def _on_sync(_button: widgets.Button) -> None:
        """Sincroniza con la sesión AIS ya autorizada; un error no cambia la lista ni el resumen."""
        try:
            with _service() as service:
                result = service.sync_now()
        except Exception as exc:
            ais_view.value = render_error(exc, "sincronizar por AIS")
            _load_sync_info()
            return
        ais_view.value = status_banner(
            f"Sincronización AIS: {format_sync_counters(result['sync'])}", "ok"
        )
        _refresh_all()

    def _on_ais_disconnect(_button: widgets.Button) -> None:
        try:
            with _service() as service:
                service.disconnect()
            ais_view.value = status_banner("Sesión AIS revocada.", "ok")
        except Exception as exc:
            ais_view.value = render_error(exc, "revocar la sesión AIS")

    def _on_clear(_button: widgets.Button) -> None:
        direction_filter.value = None
        status_filter.value = None
        text_filter.value = ""
        date_from_text.value = ""
        date_to_text.value = ""
        amount_text.value = ""
        sort_by.value = "date"
        sort_desc.value = True
        _apply_filters()

    btn_ais_status.on_click(_on_ais_status)
    btn_ais_auth.on_click(_on_ais_auth)
    btn_sync.on_click(_on_sync)
    btn_ais_disconnect.on_click(_on_ais_disconnect)
    btn_apply.on_click(lambda _b: _apply_filters())
    btn_clear.on_click(_on_clear)
    sort_by.observe(lambda _c: _apply_filters(), names="value")
    sort_desc.observe(lambda _c: _apply_filters(), names="value")
    tx_select.observe(
        lambda c: _show_detail(c["new"]) if c["name"] == "value" else None, names="value"
    )

    _refresh_all()
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(value=header("Explorador bancario", "Revolut · solo lectura · AIS")),
            sync_view,
            balance_view,
            widgets.HBox([btn_ais_status, btn_ais_auth, btn_sync, btn_ais_disconnect]),
            ais_view,
            widgets.HTML(value="<h4>Movimientos</h4>"),
            summary_view,
            widgets.HBox([direction_filter, status_filter]),
            widgets.HBox([text_filter, date_from_text, date_to_text, amount_text]),
            widgets.HBox([sort_by, sort_desc, btn_apply, btn_clear]),
            filter_view,
            list_view,
            pagination_box,
            page_view,
            widgets.HTML(value="<h4>Detalle del movimiento</h4>"),
            tx_select,
            detail_view,
        ],
        layout={"padding": "8px"},
    )


def show_bank_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_bank_explorer(settings)
