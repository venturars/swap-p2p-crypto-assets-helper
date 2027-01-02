"""Explorador de efectivo: saldo, resumen, movimientos, alta, corrección y ficha.

Solo presenta los diccionarios que devuelve ``CashService``. No importa modelos, ``banking``,
``blockchain`` ni ``web3``. Los importes son ``Decimal`` de extremo a extremo; ningún importe
pasa por ``float``. Los errores se muestran saneados: no repiten importes, referencias ni
descripciones.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import ipywidgets as widgets
from pydantic import ValidationError
from sqlalchemy.orm import Session

from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementFilter,
    CashMovementUpdate,
)
from crypto_manager.operations.service import CashService
from crypto_manager.ui.errors import error_message
from crypto_manager.ui.formatting import format_number, format_plain
from crypto_manager.ui.theme import (
    CELL_LAYOUT,
    FILTER_FIELD_CLASS,
    FILTER_GROUP_CLASS,
    FILTER_ROW_CLASS,
    JOIN_ACTIVE_CLASS,
    JOIN_CLASS,
    JOIN_ITEM_CLASS,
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

PAGE_SIZE = 10
# Números de página visibles a la vez en la paginación; el resto se alcanza con «« y »».
_PAGE_WINDOW = 5
# Campos de filtro: ancho común para que las filas alineen; la etiqueta fija ``field_style()``.
_FILTER_FIELD_LAYOUT = widgets.Layout(width="300px")
_DISPLAY_ZONE = ZoneInfo(DISPLAY_TZ)
_DEFAULT_REASON = "Corrección de movimiento de efectivo"
_DIRECTION_FILTER = [("Todos", None), ("Entradas", "incoming"), ("Salidas", "outgoing")]
_DIRECTION_FORM = [("Entrada", "incoming"), ("Salida", "outgoing")]
_LIST_HEADERS = ["Fecha", "Sentido", "Importe EUR", "Referencia", "Descripción"]
_SUMMARY_HEADERS = ["Entradas EUR", "Salidas EUR", "Neto EUR", "Movimientos"]
_FORM_CODE = "MOVIMIENTO_NO_VALIDO"
_FILTER_CODE = "FILTRO_NO_VALIDO"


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


def _sentido(direction: str) -> str:
    return "entrada" if direction == "incoming" else "salida"


def _local_day(value: datetime) -> str:
    """Día de calendario en Europe/Madrid, en formato AAAA-MM-DD."""
    return value.astimezone(_DISPLAY_ZONE).date().isoformat()


def _local_datetime(value: datetime) -> str:
    return value.astimezone(_DISPLAY_ZONE).strftime("%Y-%m-%d %H:%M")


def _midnight_utc(day: date) -> datetime:
    """Medianoche UTC del día indicado, igual que el alta de efectivo."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _optional(text: str) -> str | None:
    """Texto recortado, o ``None`` si queda vacío."""
    stripped = text.strip()
    return stripped or None


def _parse_date(text: str, field: str, code: str) -> date | None:
    value = text.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(f"{field}: fecha no válida, use AAAA-MM-DD", code=code) from exc


def _parse_amount(text: str) -> Decimal | None:
    """Importe con coma o punto decimal, siempre como ``Decimal``; nunca pasa por ``float``."""
    value = text.strip().replace(",", ".")
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("Importe no válido", code=_FORM_CODE) from exc
    if not amount.is_finite():
        raise DomainError("Importe no válido", code=_FORM_CODE)
    return amount


def render_cash_balance(balance: Decimal) -> str:
    """Saldo de efectivo en EUR, con signo menos si es negativo, en una tarjeta."""
    return (
        '<div class="cm-card"><p class="cm-balance">'
        f"<strong>Saldo de efectivo EUR:</strong> {_esc(_num(balance))}</p></div>"
    )


def render_cash_summary(summary: dict[str, Any]) -> str:
    """Totales de los movimientos filtrados en una tarjeta; muestra también un recuento de 0."""
    figures = [
        _num(summary["incoming"]),
        _num(summary["outgoing"]),
        _num(summary["net"]),
        summary["count"],
    ]
    return section_card("Resumen", table_html(_SUMMARY_HEADERS, [_row(figures)]))


def _cell_html(valor_html: str) -> widgets.HTML:
    """Celda de texto ya escapado; mismo reparto de ancho que las celdas con botón."""
    return widgets.HTML(value=f'<div class="cm-cell">{valor_html}</div>', layout=CELL_LAYOUT)


def _cell_widget(widget: widgets.Widget) -> widgets.HBox:
    """Celda que envuelve un widget interactivo con el mismo reparto de ancho que el texto."""
    celda = widgets.HBox([widget], layout=CELL_LAYOUT)
    celda.add_class("cm-cell")
    return celda


def _movement_cells(row: dict[str, Any]) -> list[str]:
    """Celdas de un movimiento ya escapadas: los mismos valores que mostraba la lista anterior."""
    return [
        _esc(_local_day(row["occurred_at"])),
        _esc(_sentido(row["direction"])),
        _esc(_num(row["amount_eur"])),
        _esc(row["counterparty_reference"] or "—"),
        _esc(row["description"] or "—"),
    ]


def _movement_widgets(
    rows: list[dict[str, Any]],
    selected: int | None,
    on_select: Callable[[int], None],
) -> list[widgets.Widget]:
    """Cabecera y una fila con widget por movimiento; la elegida lleva el resaltado del tema.

    Cada fila trae su botón «Seleccionar» («Seleccionado» si es la elegida): al pulsarlo la fila
    se marca con la clase de selección del tema y se refresca la ficha. Seleccionar no copia ni
    abre nada. Sin filas solo queda el estado vacío.
    """
    if not rows:
        vacio = empty_state("No hay movimientos de efectivo que cumplan los criterios.")
        return [widgets.HTML(value=vacio)]
    fila_layout = widgets.Layout(width="100%", align_items="center")
    # La primera celda de la cabecera queda vacía: ahí va el botón de selección de cada fila.
    head_cells = [_cell_html(""), *[_cell_html(_esc(h)) for h in _LIST_HEADERS]]
    head = widgets.HBox(head_cells, layout=fila_layout)
    head.add_class("cm-row")
    head.add_class("cm-row-head")
    head.add_class("cm-list-head")
    children: list[widgets.Widget] = [head]
    for row in rows[:PAGE_SIZE]:
        mov_id = row["id"]
        is_selected = mov_id == selected
        seleccion = widgets.Button(
            description="Seleccionado" if is_selected else "Seleccionar",
            tooltip="Ver el detalle de este movimiento",
            style=button_style("selected" if is_selected else "neutral"),
            layout=widgets.Layout(width="auto"),
        )
        seleccion.on_click(lambda _b, mid=mov_id: on_select(mid))
        fila = widgets.HBox(
            [_cell_widget(seleccion), *[_cell_html(c) for c in _movement_cells(row)]],
            layout=fila_layout,
        )
        fila.add_class("cm-row")
        if is_selected:
            fila.add_class(ROW_SELECTED_CLASS)
        children.append(fila)
    return children


def render_movement_detail(row: dict[str, Any]) -> str:
    """Ficha del movimiento con todos sus campos y el importe exacto."""
    fields = [
        ("Fecha del movimiento", _local_day(row["occurred_at"])),
        (
            "Fecha de alta",
            _local_datetime(row["created_at"]) if row.get("created_at") is not None else "—",
        ),
        ("Sentido", _sentido(row["direction"])),
        ("Importe EUR", f"{_num(row['amount_eur'])} EUR"),
        ("Referencia de contraparte", _dash(row["counterparty_reference"])),
        ("Descripción", _dash(row["description"])),
        ("Operación vinculada", _dash(row["operation_id"])),
        ("Documento vinculado", _dash(row["document_id"])),
        ("Última actualización", _local_datetime(row["updated_at"])),
    ]
    cells = "".join(
        f'<div class="cm-detail-label">{_esc(label)}</div>'
        f'<div class="cm-detail-value{" cm-detail-amount" if label == "Importe EUR" else ""}">'
        f"{_esc(value)}</div>"
        for label, value in fields
    )
    return f'<div class="cm-card"><div class="cm-detail">{cells}</div></div>'


def render_error(exc: Exception, action: str = "completar la operación") -> str:
    """Error saneado en un banner.

    Validación: campo y causa, sin valores. Dominio: su mensaje, redactado. Cualquier otra
    excepción (SQLAlchemy incluido) no muestra su texto original, porque puede llevar los
    valores de la fila en ``[parameters: …]``; muestra un mensaje genérico.
    """
    if isinstance(exc, ValidationError | DomainError):
        return status_banner(f"Error al {action}: {error_message(exc)}", "error")
    return status_banner(f"No se pudo {action}. Revisa los datos y vuelve a intentarlo.", "error")


def _filter_row(*controls: widgets.Widget, campos: bool = True) -> widgets.HBox:
    """Fila de filtros alineada; con ``campos`` marca cada control con la clase de campo del tema."""
    if campos:
        for control in controls:
            control.add_class(FILTER_FIELD_CLASS)
    fila = widgets.HBox(list(controls))
    fila.add_class(FILTER_ROW_CLASS)
    return fila


def build_cash_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el explorador de efectivo: resumen, movimientos, ficha y alta o corrección.

    Cada acción abre su propia sesión y delega en ``CashService``. Un error se muestra saneado
    y no deja cifras ni listas parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _service() -> Iterator[CashService]:
        with Session(engine) as session:
            yield CashService(session)
            session.commit()

    balance_view = widgets.HTML(value="")
    summary_view = widgets.HTML(value="")

    # Filtros con la regla de campo del tema: altura, borde y radio comunes, etiqueta uniforme.
    direction_filter = widgets.Dropdown(
        options=_DIRECTION_FILTER,
        description="Sentido",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    text_filter = widgets.Text(
        description="Texto",
        placeholder="Referencia o descripción",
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
    btn_apply = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    btn_clear = widgets.Button(description="Limpiar", style=button_style("neutral"))
    filters_box = widgets.VBox(
        [
            _filter_row(direction_filter, text_filter),
            _filter_row(date_from_text, date_to_text),
            _filter_row(btn_apply, btn_clear, campos=False),
        ]
    )
    filters_box.add_class(FILTER_GROUP_CLASS)
    filter_view = widgets.HTML(value="")
    list_box = widgets.VBox()
    pagination_box = widgets.HBox(layout=widgets.Layout(width="auto", margin="8px 0 0 0"))
    pagination_box.add_class(JOIN_CLASS)
    page_view = widgets.HTML(value="")

    btn_edit = widgets.Button(
        description="Corregir seleccionado", icon="edit", style=button_style("neutral")
    )
    detail_view = widgets.HTML(value="")

    form_title = widgets.HTML(value="<h4>Nuevo movimiento</h4>")
    form_date = widgets.Text(description="Fecha", placeholder="AAAA-MM-DD", style=field_style())
    form_amount = widgets.Text(description="Importe EUR", placeholder="0.00", style=field_style())
    form_direction = widgets.Dropdown(
        options=_DIRECTION_FORM, value="incoming", description="Sentido", style=field_style()
    )
    form_counterparty = widgets.Text(
        description="Referencia", placeholder="Referencia libre", style=field_style()
    )
    form_description = widgets.Textarea(description="Descripción", rows=4, style=field_style())
    form_reason = widgets.Text(
        description="Motivo", placeholder="Opcional, solo en corrección", style=field_style()
    )
    btn_today = widgets.Button(description="Hoy", layout=widgets.Layout(width="60px"))
    btn_save = widgets.Button(
        description="Guardar movimiento", icon="save", style=button_style("primary")
    )
    btn_new = widgets.Button(description="Nuevo", style=button_style("neutral"))
    form_view = widgets.HTML(value="")

    state: dict[str, Any] = {"rows": [], "page": 0, "editing": None, "selected": None}

    def _show_detail(mov_id: int | None) -> None:
        """Carga la ficha del movimiento seleccionado, con su fecha de alta desde la auditoría."""
        if mov_id is None or not any(r["id"] == mov_id for r in state["rows"]):
            detail_view.value = empty_state("Sin movimiento seleccionado.")
            return
        try:
            with _service() as service:
                row = service.get_movement(mov_id)
        except Exception as exc:
            detail_view.value = render_error(exc, "cargar la ficha del movimiento")
            return
        detail_view.value = render_movement_detail(row)

    def _pagination_buttons(pages: int) -> list[widgets.Widget]:
        """Grupo «« números »» con la página actual resaltada y los extremos deshabilitados."""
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

    def _render_page() -> None:
        """Pinta la página visible con la fila elegida resaltada, su paginación y su ficha."""
        rows = state["rows"]
        pages = max(1, -(-len(rows) // PAGE_SIZE))
        state["page"] = min(max(state["page"], 0), pages - 1)
        start = state["page"] * PAGE_SIZE
        current = rows[start : start + PAGE_SIZE]
        if state["selected"] not in [r["id"] for r in current]:
            # Sin la fila elegida en la página manda la primera; sin filas no hay selección.
            state["selected"] = current[0]["id"] if current else None
        list_box.children = _movement_widgets(current, state["selected"], _select_movement)
        page_view.value = (
            f"<p>Página {format_number(state['page'] + 1)} de {format_number(pages)} · {format_number(len(rows))} movimientos</p>"
            if rows
            else ""
        )
        pagination_box.children = _pagination_buttons(pages) if rows else []
        _show_detail(state["selected"])

    def _select_movement(mov_id: int) -> None:
        """Marca la fila pulsada, la resalta y refresca su ficha; no copia ni abre nada."""
        state["selected"] = mov_id
        _render_page()

    def _clear_results() -> None:
        """Vacía resumen, lista, paginación y ficha: no quedan cifras ni filas anteriores."""
        state["rows"] = []
        state["page"] = 0
        state["selected"] = None
        summary_view.value = ""
        list_box.children = []
        page_view.value = ""
        pagination_box.children = []
        _show_detail(None)

    def _go_to_page(page: int) -> None:
        state["page"] = page
        _render_page()

    def _apply_filters() -> None:
        try:
            flt = CashMovementFilter(
                direction=direction_filter.value,
                text=text_filter.value,
                date_from=_parse_date(date_from_text.value, "Desde", _FILTER_CODE),
                date_to=_parse_date(date_to_text.value, "Hasta", _FILTER_CODE),
            )
            with _service() as service:
                rows = service.list_rows(flt)
                summary = service.summary(flt)
        except Exception as exc:
            filter_view.value = render_error(exc, "aplicar el filtro")
            _clear_results()
            return
        filter_view.value = ""
        summary_view.value = render_cash_summary(summary)
        state["rows"] = rows
        state["page"] = 0
        _render_page()

    def _refresh_all() -> None:
        """Recalcula saldo, resumen y lista desde la base; un fallo no deja cifras parciales."""
        try:
            with _service() as service:
                balance = service.cash_balance()
        except Exception as exc:
            balance_view.value = render_error(exc, "calcular el saldo de efectivo")
            _clear_results()
            return
        balance_view.value = render_cash_balance(balance)
        _apply_filters()

    def _clear_form() -> None:
        state["editing"] = None
        form_title.value = "<h4>Nuevo movimiento</h4>"
        form_date.value = ""
        form_amount.value = ""
        form_direction.value = "incoming"
        form_counterparty.value = ""
        form_description.value = ""
        form_reason.value = ""
        btn_save.description = "Guardar movimiento"

    def _form_fields() -> dict[str, Any]:
        """Campos del formulario ya convertidos; lanza ``DomainError`` si falta fecha o importe."""
        day = _parse_date(form_date.value, "Fecha", _FORM_CODE)
        if day is None:
            raise DomainError("Fecha obligatoria, use AAAA-MM-DD", code=_FORM_CODE)
        amount = _parse_amount(form_amount.value)
        if amount is None:
            raise DomainError("Importe obligatorio", code=_FORM_CODE)
        return {
            "occurred_at": _midnight_utc(day),
            "amount_eur": amount,
            "direction": form_direction.value,
            "counterparty_reference": _optional(form_counterparty.value),
            "description": _optional(form_description.value),
        }

    def _on_save(_button: widgets.Button) -> None:
        try:
            fields = _form_fields()
            with _service() as service:
                if state["editing"] is None:
                    service.add_movement(CashMovementCreate(**fields))
                    done = "Movimiento registrado."
                else:
                    reason = _optional(form_reason.value) or _DEFAULT_REASON
                    service.update_movement(state["editing"], CashMovementUpdate(**fields), reason)
                    done = "Corrección registrada."
        except Exception as exc:
            form_view.value = render_error(exc, "guardar el movimiento")
            return
        _clear_form()
        form_view.value = status_banner(done, "ok")
        _refresh_all()

    def _on_edit(_button: widgets.Button) -> None:
        mov_id = state["selected"]
        if mov_id is None:
            form_view.value = status_banner("Seleccione un movimiento para corregir.", "warning")
            return
        try:
            with _service() as service:
                row = service.get_movement(mov_id)
        except Exception as exc:
            form_view.value = render_error(exc, "cargar el movimiento")
            return
        state["editing"] = mov_id
        form_title.value = f"<h4>Corregir movimiento {_esc(mov_id)}</h4>"
        form_date.value = _local_day(row["occurred_at"])
        form_amount.value = format_plain(row["amount_eur"])
        form_direction.value = row["direction"]
        form_counterparty.value = row["counterparty_reference"] or ""
        form_description.value = row["description"] or ""
        form_reason.value = ""
        btn_save.description = "Guardar corrección"
        form_view.value = ""

    def _on_new(_button: widgets.Button) -> None:
        _clear_form()
        form_view.value = ""

    def _on_today(_button: widgets.Button) -> None:
        """Rellena la fecha del alta con el día de hoy en Europe/Madrid."""
        form_date.value = datetime.now(ZoneInfo(DISPLAY_TZ)).date().isoformat()

    def _on_clear(_button: widgets.Button) -> None:
        direction_filter.value = None
        text_filter.value = ""
        date_from_text.value = ""
        date_to_text.value = ""
        _apply_filters()

    btn_apply.on_click(lambda _b: _apply_filters())
    btn_clear.on_click(_on_clear)
    btn_edit.on_click(_on_edit)
    btn_save.on_click(_on_save)
    btn_new.on_click(_on_new)
    btn_today.on_click(_on_today)

    _refresh_all()
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(value=header("Explorador de efectivo", "EUR · registro manual · local")),
            balance_view,
            summary_view,
            widgets.HTML(value="<h4>Movimientos</h4>"),
            filters_box,
            filter_view,
            list_box,
            pagination_box,
            page_view,
            widgets.HTML(value="<h4>Detalle del movimiento</h4>"),
            btn_edit,
            detail_view,
            widgets.HTML(value="<h4>Alta y corrección</h4>"),
            form_title,
            widgets.HBox([form_date, btn_today, form_amount, form_direction]),
            widgets.HBox([form_counterparty, form_reason]),
            form_description,
            widgets.HBox([btn_save, btn_new]),
            form_view,
        ],
        layout={"padding": "8px"},
    )


def show_cash_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_cash_explorer(settings)
