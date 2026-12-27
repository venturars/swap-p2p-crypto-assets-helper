"""Explorador bancario: cobertura de 90 días, AIS de solo lectura, extractos y adjuntos.

Solo presenta los diccionarios que devuelven ``BankSyncService``, ``AccountingService`` y
``DocumentService``. No importa modelos ni el cliente AIS. La conexión AIS se bloquea cuando
hay un hueco superior a 90 días; la importación de extractos CSV/XLSX permanece siempre
disponible para cerrarlo.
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

from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.documents.service import DocumentService
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import AccountingService, BankSyncService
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
    "Origen",
    "Adjuntos",
]
PAGE_SIZE = 10
_PAGE_WINDOW = 5


def _esc(value: Any) -> str:
    """Escapa cualquier valor procedente de la base antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _num(value: Decimal | int) -> str:
    """Muestra un importe tal cual está en la base, sin redondear ni estimar."""
    return format(Decimal(value), "f")


def _when(value: Any) -> str:
    return "—" if value is None else str(value)


def _row(cells: list[Any]) -> str:
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _error_text(exc_or_text: Any) -> str:
    """Texto de error saneado, sin credenciales ni secretos."""
    return redact_text(str(exc_or_text))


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


def _uploaded_bytes(upload: widgets.FileUpload) -> tuple[str, bytes]:
    """Extrae nombre y bytes del widget de subida, en cualquiera de sus formatos."""
    value = upload.value
    if isinstance(value, dict):
        name = str(value.get("name", ""))
        content = value.get("content", b"")
    elif isinstance(value, (list, tuple)) and value:
        item = value[0]
        name = str(item.get("name", ""))
        content = item.get("content", b"")
    else:
        raise ValueError("Selecciona un fichero antes de subir")
    if isinstance(content, memoryview):
        content = content.tobytes()
    if not isinstance(content, bytes):
        content = bytes(content)
    return name, content


def render_coverage(coverage: dict[str, Any]) -> str:
    """Aviso de cobertura: si hay hueco >90 días pide CSV/XLSX y bloquea AIS."""
    kind = "warning" if coverage["requires_csv"] else "ok"
    return status_banner(coverage["message"], kind)


def render_transactions(rows: list[dict[str, Any]]) -> str:
    """Una página de movimientos bancarios en HTML, con el número de adjuntos."""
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
                    row["source_file"] or row["source_format"] or row["provider"],
                    len(row.get("documents", [])),
                ]
            )
            for row in rows[:PAGE_SIZE]
        ],
    )


_SUMMARY_TOTAL_HEADERS = ["Entradas EUR", "Salidas EUR", "Neto EUR", "Movimientos"]
_SUMMARY_BREAKDOWN_HEADERS = ["Entradas EUR", "Salidas EUR", "Neto EUR", "Movimientos"]


def _summary_figures(item: dict[str, Any]) -> list[Any]:
    """Cifras de un resumen ya calculado por ``BankSyncService.summary``, sin sumar aquí."""
    return [
        _num(item["incoming"]),
        _num(item["outgoing"]),
        _num(item["net"]),
        item["count"],
    ]


def render_bank_summary(summary: dict[str, Any]) -> str:
    """Resumen agregado en HTML: totales y desgloses por contraparte y por mes.

    Solo presenta lo que devuelve ``BankSyncService.summary``; no suma ni agrupa. Las
    contrapartes y los meses se escapan antes de pintarse.
    """
    if summary["count"] == 0:
        return empty_state("No hay movimientos que resumir con estos filtros.")
    totals = table_html(_SUMMARY_TOTAL_HEADERS, [_row(_summary_figures(summary))])
    counterparties = table_html(
        ["Contraparte", *_SUMMARY_BREAKDOWN_HEADERS],
        [
            _row([item["counterparty"], *_summary_figures(item)])
            for item in summary["by_counterparty"]
        ],
    )
    months = table_html(
        ["Mes", *_SUMMARY_BREAKDOWN_HEADERS],
        [_row([item["month"], *_summary_figures(item)]) for item in summary["by_month"]],
    )
    return (
        f"<h4>Resumen</h4>{totals}<h4>Por contraparte</h4>{counterparties}<h4>Por mes</h4>{months}"
    )


def render_transaction_detail(row: dict[str, Any]) -> str:
    """Ficha legible del movimiento seleccionado, con sus justificantes adjuntos."""
    documents = row.get("documents", [])
    doc_lines = (
        "<ul>"
        + "".join(
            f"<li>{_esc(doc['original_filename'])} · {_esc(doc['file_type'])} · "
            f"{_esc(doc['file_size'])} bytes · {_esc(_when(doc['uploaded_at']))}</li>"
            for doc in documents
        )
        + "</ul>"
        if documents
        else "<p>Sin justificantes adjuntos.</p>"
    )
    fields = [
        ("Fecha de registro", row["booking_date"]),
        ("Fecha de valor", row["value_date"] or "—"),
        ("Sentido", "entrada" if row["direction"] == "incoming" else "salida"),
        ("Importe EUR", f"{_num(row['amount_eur'])} {row['currency']}"),
        ("Estado", row["status"]),
        ("Contraparte", row["counterparty_name"] or "—"),
        ("IBAN enmascarado", row["counterparty_iban_masked"] or "—"),
        ("Referencia", row["reference"] or "—"),
        ("Descripción", row["description"] or "—"),
        ("Proveedor", row["provider"]),
        ("Identificador proveedor", row["provider_tx_id"] or "—"),
        ("Origen", row["source_file"] or row["source_format"] or "—"),
        ("Clasificación", row["classification"] or "—"),
        ("Operación vinculada", row["operation_id"] or "—"),
    ]
    lines = "".join(
        f"<p><strong>{_esc(label)}:</strong> {_esc(value)}</p>" for label, value in fields
    )
    return (
        f'<div class="cm-card"><div class="cm-card-title">'
        f"{_esc('Detalle del movimiento bancario')}</div>"
        f"{lines}<p><strong>Justificantes adjuntos:</strong></p>{doc_lines}</div>"
    )


def render_error(exc: Exception, action: str = "cargar la banca") -> str:
    """Error saneado en un banner; ``action`` nombra la operación que falló."""
    return status_banner(f"Error al {action}: {_error_text(exc)}", "error")


def _tx_label(row: dict[str, Any]) -> str:
    return (
        f"{row['booking_date']} · {'entrada' if row['direction'] == 'incoming' else 'salida'} · "
        f"{_num(row['amount_eur'])} EUR · {row['counterparty_name'] or 'sin contraparte'}"
    )


def build_bank_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el explorador bancario con cobertura, AIS, extractos, filtros y adjuntos.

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

    coverage_view = widgets.HTML(value="")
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
    bank_code = widgets.Text(description="Código SCA", placeholder="code del retorno")
    btn_ais_sync = widgets.Button(
        description="Completar y sincronizar",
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

    statement_upload = widgets.FileUpload(
        description="Extracto",
        accept=".csv,.xlsx",
        multiple=False,
        layout=widgets.Layout(width="auto"),
    )
    btn_statement_import = widgets.Button(
        description="Importar CSV/XLSX",
        icon="upload",
        style=button_style("primary"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    statement_view = widgets.HTML(value="")

    provider_filter = widgets.Dropdown(options=[("Todos", None)], description="Proveedor")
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
    summary_view = widgets.HTML(value="")
    list_view = widgets.HTML(value="")

    tx_select = widgets.Dropdown(options=[], description="Movimiento")
    detail_view = widgets.HTML(value="")
    doc_select = widgets.Dropdown(options=[], description="Adjunto")
    attachment_upload = widgets.FileUpload(
        description="Adjunto",
        accept=".pdf,.jpg,.jpeg,.png",
        multiple=False,
        layout=widgets.Layout(width="auto"),
    )
    doc_category = widgets.Text(description="Categoría", placeholder="Justificante")
    doc_description = widgets.Text(description="Nota", placeholder="Descripción opcional")
    btn_doc_upload = widgets.Button(
        description="Subir adjunto",
        icon="upload",
        style=button_style("primary"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    btn_doc_download = widgets.Button(
        description="Descargar / vista previa",
        style=button_style("neutral"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    btn_doc_unlink = widgets.Button(
        description="Desvincular adjunto",
        style=button_style("deactivate"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    attachment_view = widgets.HTML(value="")

    state: dict[str, Any] = {"rows": [], "page": 0, "coverage": None, "callback": None}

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
                tooltip=f"Página {index + 1}",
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
        docs = row.get("documents", []) if row is not None else []
        doc_select.options = [(d["original_filename"], d["id"]) for d in docs]
        doc_select.value = docs[0]["id"] if docs else None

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

    def _load_coverage() -> None:
        """Recalcula el banner de cobertura y habilita o bloquea las acciones AIS."""
        try:
            with _service() as service:
                coverage = service.coverage()
            with Session(engine) as session:
                balance = AccountingService(session).dashboard_summary()["eur_revolut_balance"]
        except Exception as exc:
            coverage_view.value = render_error(exc, "consultar la cobertura bancaria")
            return
        state["coverage"] = coverage
        bloqueado = coverage.get("requires_csv") is True
        btn_ais_auth.disabled = bloqueado
        btn_ais_sync.disabled = bloqueado
        bank_code.disabled = bloqueado
        coverage_view.value = render_coverage(coverage)
        balance_view.value = f"<p><strong>Saldo Revolut EUR:</strong> {_esc(_num(balance))}</p>"

    def _load_provider_options() -> None:
        """Opciones de proveedor a partir de todos los movimientos, sin depender de los filtros."""
        try:
            with _service() as service:
                providers = sorted({r["provider"] for r in service.list_transactions()})
        except Exception as exc:
            filter_view.value = render_error(exc, "cargar los proveedores")
            return
        actual = provider_filter.value
        if actual not in {None, *providers}:
            actual = None
        provider_filter.options = [("Todos", None), *((p, p) for p in providers)]
        provider_filter.value = actual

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
                provider=provider_filter.value,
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
        _load_coverage()
        _load_provider_options()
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

    def _finish_local(callback: Any, timeout: float) -> None:
        """Espera el retorno en segundo plano y completa la autorización con el ``code``.

        Solo asigna textos y llama a ``_refresh_all``. Un error del banco o el vencimiento del
        plazo no crean sesión; el campo de código SCA sigue disponible como respaldo.
        """
        try:
            code = callback.wait_code(timeout)
            with _service() as service:
                result = service.complete_and_sync(code)
            ais_view.value = status_banner(
                f"Autorización completada y sincronizada: {result['sync']}", "ok"
            )
        except Exception as exc:
            ais_view.value = render_error(exc, "completar la autorización AIS")
        finally:
            callback.close()
            if state.get("callback") is callback:
                state["callback"] = None
        _refresh_all()

    def _on_ais_auth(_button: widgets.Button) -> None:
        _close_callback()
        try:
            with _service() as service:
                result = service.start_local_authorization()
        except Exception as exc:
            ais_view.value = render_error(exc, "iniciar la autorización AIS")
            _load_coverage()
            return
        callback = result["callback"]
        state["callback"] = callback
        ais_view.value = (
            status_banner(
                "El navegador mostrará un aviso de certificado autofirmado la primera vez: "
                "acéptelo para completar el retorno.",
                "warning",
            )
            + status_banner(f"Abre esta URL para autorizar Revolut: {result.get('url')}", "ok")
            + status_banner(
                "Esperando el retorno local. Si no llega, use el campo de código SCA.",
                "ok",
            )
        )
        threading.Thread(
            target=_finish_local,
            args=(callback, result["timeout_seconds"]),
            name="bank-local-callback",
            daemon=True,
        ).start()

    def _on_ais_sync(_button: widgets.Button) -> None:
        code = bank_code.value.strip()
        if not code:
            ais_view.value = status_banner("Pega el código SCA del retorno.", "warning")
            return
        try:
            with _service() as service:
                result = service.complete_and_sync(code)
            ais_view.value = status_banner(f"Sincronización AIS: {result['sync']}", "ok")
        except Exception as exc:
            ais_view.value = render_error(exc, "sincronizar por AIS")
            _load_coverage()
        _refresh_all()

    def _on_ais_disconnect(_button: widgets.Button) -> None:
        try:
            with _service() as service:
                service.disconnect()
            ais_view.value = status_banner("Sesión AIS revocada.", "ok")
        except Exception as exc:
            ais_view.value = render_error(exc, "revocar la sesión AIS")

    def _on_statement_import(_button: widgets.Button) -> None:
        try:
            name, content = _uploaded_bytes(statement_upload)
            with _service() as service:
                result = service.import_statement(content, name)
            statement_view.value = status_banner(f"Extracto importado: {result}", "ok")
        except Exception as exc:
            statement_view.value = render_error(exc, "importar el extracto CSV/XLSX")
        _refresh_all()

    def _on_clear(_button: widgets.Button) -> None:
        provider_filter.value = None
        direction_filter.value = None
        status_filter.value = None
        text_filter.value = ""
        date_from_text.value = ""
        date_to_text.value = ""
        amount_text.value = ""
        sort_by.value = "date"
        sort_desc.value = True
        _apply_filters()

    def _on_doc_upload(_button: widgets.Button) -> None:
        tx_id = tx_select.value
        if tx_id is None:
            attachment_view.value = status_banner(
                "Selecciona un movimiento antes de subir un adjunto.", "warning"
            )
            return
        try:
            name, content = _uploaded_bytes(attachment_upload)
            with Session(engine) as session:
                doc = DocumentService(settings, session).upload(
                    content,
                    name,
                    category=doc_category.value.strip() or None,
                    description=doc_description.value.strip() or None,
                    bank_transaction_id=tx_id,
                )
                filename, sha = doc.original_filename, doc.sha256
                session.commit()
            attachment_view.value = status_banner(
                f"Adjunto guardado: {filename} ({sha[:12]})", "ok"
            )
        except Exception as exc:
            attachment_view.value = render_error(exc, "subir el adjunto")
        _apply_filters()

    def _on_doc_download(_button: widgets.Button) -> None:
        doc_id = doc_select.value
        if doc_id is None:
            attachment_view.value = status_banner(
                "Selecciona un adjunto para descargar.", "warning"
            )
            return
        try:
            from IPython.display import FileLink, display

            with Session(engine) as session:
                service = DocumentService(settings, session)
                doc = service.get_document(doc_id)
                path = service.resolve_path(doc)
                if doc.file_type.lower() in {"txt", "csv"}:
                    attachment_view.value = status_banner(service.read_preview(doc), "ok")
                    return
                display(FileLink(str(path)))
            attachment_view.value = status_banner(
                f"Enlace de descarga: {doc.original_filename}", "ok"
            )
        except Exception as exc:
            attachment_view.value = render_error(exc, "descargar el adjunto")

    def _on_doc_unlink(_button: widgets.Button) -> None:
        doc_id = doc_select.value
        if doc_id is None:
            attachment_view.value = status_banner(
                "Selecciona un adjunto para desvincular.", "warning"
            )
            return
        try:
            with Session(engine) as session:
                DocumentService(settings, session).unassociate_bank_transaction(
                    doc_id, reason="Desvinculado desde el explorador bancario"
                )
                session.commit()
            attachment_view.value = status_banner("Adjunto desvinculado del movimiento.", "ok")
        except Exception as exc:
            attachment_view.value = render_error(exc, "desvincular el adjunto")
        _apply_filters()

    btn_ais_status.on_click(_on_ais_status)
    btn_ais_auth.on_click(_on_ais_auth)
    btn_ais_sync.on_click(_on_ais_sync)
    btn_ais_disconnect.on_click(_on_ais_disconnect)
    btn_statement_import.on_click(_on_statement_import)
    btn_apply.on_click(lambda _b: _apply_filters())
    btn_clear.on_click(_on_clear)
    sort_by.observe(lambda _c: _apply_filters(), names="value")
    sort_desc.observe(lambda _c: _apply_filters(), names="value")
    tx_select.observe(
        lambda c: _show_detail(c["new"]) if c["name"] == "value" else None, names="value"
    )
    btn_doc_upload.on_click(_on_doc_upload)
    btn_doc_download.on_click(_on_doc_download)
    btn_doc_unlink.on_click(_on_doc_unlink)

    _refresh_all()
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Explorador bancario", "Revolut · solo lectura · cobertura AIS de 90 días"
                )
            ),
            coverage_view,
            balance_view,
            widgets.HBox([btn_ais_status, btn_ais_auth, btn_ais_disconnect]),
            widgets.HBox([bank_code, btn_ais_sync]),
            ais_view,
            widgets.HBox([statement_upload, btn_statement_import]),
            statement_view,
            widgets.HTML(value="<h4>Movimientos</h4>"),
            widgets.HBox([provider_filter, direction_filter, status_filter]),
            widgets.HBox([text_filter, date_from_text, date_to_text, amount_text]),
            widgets.HBox([sort_by, sort_desc, btn_apply, btn_clear]),
            filter_view,
            summary_view,
            list_view,
            pagination_box,
            page_view,
            widgets.HTML(value="<h4>Detalle y justificantes</h4>"),
            tx_select,
            detail_view,
            widgets.HBox([doc_select, btn_doc_download, btn_doc_unlink]),
            widgets.HBox([attachment_upload, doc_category, doc_description, btn_doc_upload]),
            attachment_view,
        ],
        layout={"padding": "8px"},
    )


def show_bank_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_bank_explorer(settings)
