"""Explorador de efectivo: saldo, resumen, movimientos, alta, corrección y ficha.

Solo presenta los diccionarios que devuelve ``CashService``. No importa modelos, ``banking``,
``blockchain`` ni ``web3``. Los importes son ``Decimal`` de extremo a extremo; ningún importe
pasa por ``float``. Los errores se muestran saneados: no repiten importes, referencias,
descripciones ni recibos.
"""

from __future__ import annotations

import html
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

import ipywidgets as widgets
from pydantic import ValidationError
from sqlalchemy.orm import Session

from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementFilter,
    CashMovementUpdate,
)
from crypto_manager.operations.service import CashService
from crypto_manager.ui.theme import (
    JOIN_CLASS,
    JOIN_ITEM_CLASS,
    button_style,
    empty_state,
    header,
    status_banner,
    style_tag,
    table_html,
)

PAGE_SIZE = 10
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


def _num(value: Decimal | int) -> str:
    """Muestra un importe tal cual está en la base, sin redondear ni estimar."""
    return format(Decimal(value), "f")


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
    """Medianoche UTC del día indicado, igual que el alta del tablero."""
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
    """Saldo de efectivo en EUR, con signo menos si es negativo."""
    return (
        f'<p class="cm-balance"><strong>Saldo de efectivo EUR:</strong> {_esc(_num(balance))}</p>'
    )


def render_cash_summary(summary: dict[str, Any]) -> str:
    """Totales de los movimientos filtrados; muestra también un recuento de 0."""
    figures = [
        _num(summary["incoming"]),
        _num(summary["outgoing"]),
        _num(summary["net"]),
        summary["count"],
    ]
    return f"<h4>Resumen</h4>{table_html(_SUMMARY_HEADERS, [_row(figures)])}"


def render_movements(rows: list[dict[str, Any]]) -> str:
    """Una página de movimientos de efectivo, como máximo ``PAGE_SIZE`` filas."""
    if not rows:
        return empty_state("No hay movimientos de efectivo que cumplan los criterios.")
    return table_html(
        _LIST_HEADERS,
        [
            _row(
                [
                    _local_day(row["occurred_at"]),
                    _sentido(row["direction"]),
                    _num(row["amount_eur"]),
                    row["counterparty_reference"] or "—",
                    row["description"] or "—",
                ]
            )
            for row in rows[:PAGE_SIZE]
        ],
    )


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
        ("Número de recibo", _dash(row["receipt_number"])),
        ("Notas", _dash(row["notes"])),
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
    if isinstance(exc, ValidationError):
        detail = redact_text(
            "; ".join(
                f"{'.'.join(str(part) for part in err['loc']) or 'campo'}: {err['msg']}"
                for err in exc.errors()
            )
        )
    elif isinstance(exc, DomainError):
        detail = redact_text(exc.message)
    else:
        return status_banner(
            f"No se pudo {action}. Revisa los datos y vuelve a intentarlo.", "error"
        )
    return status_banner(f"Error al {action}: {detail}", "error")


def _tx_label(row: dict[str, Any]) -> str:
    return (
        f"{_local_day(row['occurred_at'])} · {_sentido(row['direction'])} · "
        f"{_num(row['amount_eur'])} EUR · {row['counterparty_reference'] or 'sin referencia'}"
    )


def build_cash_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el explorador de efectivo: saldo, resumen, lista, alta, corrección y ficha.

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
    direction_filter = widgets.Dropdown(options=_DIRECTION_FILTER, description="Sentido")
    text_filter = widgets.Text(description="Texto", placeholder="Referencia, descripción o recibo")
    date_from_text = widgets.Text(description="Desde", placeholder="AAAA-MM-DD")
    date_to_text = widgets.Text(description="Hasta", placeholder="AAAA-MM-DD")
    btn_apply = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    btn_clear = widgets.Button(description="Limpiar", style=button_style("neutral"))
    filter_view = widgets.HTML(value="")
    summary_view = widgets.HTML(value="")
    list_view = widgets.HTML(value="")
    btn_prev = widgets.Button(
        description="«", tooltip="Anterior", layout=widgets.Layout(width="auto")
    )
    btn_next = widgets.Button(
        description="»", tooltip="Siguiente", layout=widgets.Layout(width="auto")
    )
    page_label = widgets.HTML(value="")
    pagination_box = widgets.HBox([btn_prev, page_label, btn_next])
    pagination_box.add_class(JOIN_CLASS)
    btn_prev.add_class(JOIN_ITEM_CLASS)
    btn_next.add_class(JOIN_ITEM_CLASS)

    tx_select = widgets.Dropdown(options=[], description="Movimiento")
    btn_edit = widgets.Button(
        description="Corregir seleccionado", icon="edit", style=button_style("neutral")
    )
    detail_view = widgets.HTML(value="")

    form_title = widgets.HTML(value="<h4>Nuevo movimiento</h4>")
    form_date = widgets.Text(description="Fecha", placeholder="AAAA-MM-DD")
    form_amount = widgets.Text(description="Importe EUR", placeholder="0.00")
    form_direction = widgets.Dropdown(
        options=_DIRECTION_FORM, value="incoming", description="Sentido"
    )
    form_counterparty = widgets.Text(description="Referencia", placeholder="Referencia libre")
    form_description = widgets.Text(description="Descripción")
    form_receipt = widgets.Text(description="Recibo")
    form_notes = widgets.Textarea(description="Notas")
    form_reason = widgets.Text(description="Motivo", placeholder="Opcional, solo en corrección")
    btn_save = widgets.Button(
        description="Guardar movimiento", icon="save", style=button_style("primary")
    )
    btn_new = widgets.Button(description="Nuevo", style=button_style("neutral"))
    form_view = widgets.HTML(value="")

    state: dict[str, Any] = {"rows": [], "page": 0, "editing": None}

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

    def _render_page() -> None:
        rows = state["rows"]
        pages = max(1, -(-len(rows) // PAGE_SIZE))
        state["page"] = min(max(state["page"], 0), pages - 1)
        start = state["page"] * PAGE_SIZE
        current = rows[start : start + PAGE_SIZE]
        list_view.value = render_movements(current)
        page_label.value = (
            f"Página {state['page'] + 1} de {pages} · {len(rows)} movimientos" if rows else ""
        )
        btn_prev.disabled = state["page"] == 0
        btn_next.disabled = state["page"] >= pages - 1
        tx_select.options = [(_tx_label(r), r["id"]) for r in current]
        tx_select.value = current[0]["id"] if current else None
        _show_detail(tx_select.value)

    def _clear_results() -> None:
        """Vacía resumen, lista, paginación y ficha: no quedan cifras ni filas anteriores."""
        state["rows"] = []
        state["page"] = 0
        summary_view.value = ""
        list_view.value = ""
        page_label.value = ""
        tx_select.options = []
        tx_select.value = None
        _show_detail(None)

    def _go_to_page(delta: int) -> None:
        state["page"] += delta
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
        form_receipt.value = ""
        form_notes.value = ""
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
            "receipt_number": _optional(form_receipt.value),
            "notes": _optional(form_notes.value),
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
        mov_id = tx_select.value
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
        form_amount.value = _num(row["amount_eur"])
        form_direction.value = row["direction"]
        form_counterparty.value = row["counterparty_reference"] or ""
        form_description.value = row["description"] or ""
        form_receipt.value = row["receipt_number"] or ""
        form_notes.value = row["notes"] or ""
        form_reason.value = ""
        btn_save.description = "Guardar corrección"
        form_view.value = ""

    def _on_new(_button: widgets.Button) -> None:
        _clear_form()
        form_view.value = ""

    def _on_clear(_button: widgets.Button) -> None:
        direction_filter.value = None
        text_filter.value = ""
        date_from_text.value = ""
        date_to_text.value = ""
        _apply_filters()

    btn_apply.on_click(lambda _b: _apply_filters())
    btn_clear.on_click(_on_clear)
    btn_prev.on_click(lambda _b: _go_to_page(-1))
    btn_next.on_click(lambda _b: _go_to_page(1))
    btn_edit.on_click(_on_edit)
    btn_save.on_click(_on_save)
    btn_new.on_click(_on_new)
    tx_select.observe(
        lambda c: _show_detail(c["new"]) if c["name"] == "value" else None, names="value"
    )

    _refresh_all()
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(value=header("Explorador de efectivo", "EUR · registro manual · local")),
            balance_view,
            widgets.HTML(value="<h4>Movimientos</h4>"),
            summary_view,
            widgets.HBox([direction_filter, text_filter]),
            widgets.HBox([date_from_text, date_to_text, btn_apply, btn_clear]),
            filter_view,
            list_view,
            pagination_box,
            widgets.HTML(value="<h4>Detalle del movimiento</h4>"),
            widgets.HBox([tx_select, btn_edit]),
            detail_view,
            widgets.HTML(value="<h4>Alta y corrección</h4>"),
            form_title,
            widgets.HBox([form_date, form_amount, form_direction]),
            widgets.HBox([form_counterparty, form_description]),
            widgets.HBox([form_receipt, form_reason]),
            form_notes,
            widgets.HBox([btn_save, btn_new]),
            form_view,
        ],
        layout={"padding": "8px"},
    )


def show_cash_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_cash_explorer(settings)
