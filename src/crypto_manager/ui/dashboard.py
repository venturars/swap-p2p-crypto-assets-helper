"""Tablero ipywidgets: solo presenta datos y delega el cálculo a los servicios."""

from __future__ import annotations

import html
import threading
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient, quote_commission
from crypto_manager.config.logging import redact_text
from crypto_manager.config.plan_lifecycle import cleanup_completed_plan
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.documents.service import DocumentService
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    OperationCreate,
    OperationType,
    OperationUpdate,
)
from crypto_manager.operations.service import (
    AccountingService,
    BankSyncService,
    CashService,
    OperationService,
    WalletService,
)
from crypto_manager.ui.theme import status_banner


def _parse_decimal(text: str, field: str, *, required: bool = False) -> Decimal | None:
    value = str(text or "").strip()
    if not value:
        if required:
            raise ValueError(f"{field} es obligatorio")
        return None
    try:
        return Decimal(value.replace(",", "."))
    except InvalidOperation as exc:
        raise ValueError(f"{field} debe ser un número decimal válido") from exc


def _date_to_utc(value: date | datetime | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.combine(value, time.min, tzinfo=UTC)


def _format_decimal(value: Decimal, places: int = 2) -> str:
    return f"{Decimal(value):,.{places}f}"


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def _panel(title: str, *children: widgets.Widget) -> widgets.VBox:
    header = widgets.HTML(value=f"<h3>{_esc(title)}</h3>")
    return widgets.VBox([header, *children], layout={"padding": "8px"})


def _info_panel(title: str, phase: str, message: str) -> widgets.VBox:
    body = widgets.HTML(
        value=f"<h3>{_esc(title)}</h3><p>{_esc(message)}</p>"
        f"<p><em>Fase pendiente: {_esc(phase)}</em></p>"
    )
    return widgets.VBox([body], layout={"padding": "8px"})


def build_dashboard(settings: Settings | None = None) -> widgets.Tab:
    """Construye el tablero con pestañas de Fase 1 y paneles informativos."""
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)
    cleanup_completed_plan()

    @contextmanager
    def session_scope():
        session = Session(engine)
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    tab = widgets.Tab(layout={"width": "100%"})

    # --- Dashboard ---
    dash_metrics = widgets.HTML(value="<p>Pulsa Actualizar para cargar el resumen.</p>")
    dash_out = widgets.Output()
    btn_refresh = widgets.Button(description="Actualizar", button_style="info")

    # --- Operaciones ---
    op_type = widgets.Dropdown(
        options=[(t.value, t.value) for t in OperationType],
        value=OperationType.BUY_CRYPTO_EUR.value,
        description="Tipo",
    )
    with session_scope() as session:
        available_assets = [
            (asset.code, asset.id) for asset in AccountingService(session).list_assets()
        ]
    op_date = widgets.DatePicker(description="Fecha", value=date.today())
    op_eur = widgets.Text(description="EUR", placeholder="0.00")
    op_asset = widgets.Dropdown(
        options=available_assets or [("Sin activos", None)],
        description="Activo",
    )
    op_crypto = widgets.Text(description="Cantidad", placeholder="0.000000")
    op_rate = widgets.Text(description="Cambio", placeholder="0.0000000000")
    op_fee = widgets.Text(description="Comisión EUR", placeholder="0.00")
    op_fee_crypto = widgets.Text(description="Comisión activo", placeholder="0.000000")
    op_commission_pct = widgets.Text(description="Comisión %", placeholder="vacío = global (2,5 %)")
    btn_op_fx = widgets.Button(description="Tipo ECB", button_style="info")
    op_desc = widgets.Text(description="Descripción", placeholder="Concepto")
    op_counterparty = widgets.Text(description="Contraparte ID", placeholder="ID numérico")
    btn_op_create = widgets.Button(description="Dar de alta", button_style="success")
    op_out = widgets.Output()

    flt_type = widgets.Dropdown(
        options=[("Todos", None)] + [(t.value, t.value) for t in OperationType],
        description="Filtrar tipo",
    )
    flt_status = widgets.Text(description="Estado", placeholder="pending / completed")
    flt_from = widgets.DatePicker(description="Desde")
    flt_to = widgets.DatePicker(description="Hasta")
    flt_text = widgets.Text(description="Texto", placeholder="Buscar en descripción")
    btn_op_filter = widgets.Button(description="Filtrar")
    op_list = widgets.HTML(value="<p>Sin datos cargados.</p>")

    op_review_id = widgets.Text(description="Operación ID", placeholder="UUID")
    op_review_status = widgets.Dropdown(
        options=["manual_review", "pending"], description="Clasificación"
    )
    btn_op_review = widgets.Button(description="Cambiar clasificación")
    op_review_out = widgets.Output()

    # --- Efectivo ---
    cash_date = widgets.DatePicker(description="Fecha", value=date.today())
    cash_amount = widgets.Text(description="Importe EUR", placeholder="0.00")
    cash_direction = widgets.Dropdown(
        options=[("incoming", "incoming"), ("outgoing", "outgoing")],
        value="incoming",
        description="Dirección",
    )
    cash_reference = widgets.Text(description="Referencia")
    cash_desc = widgets.Text(description="Descripción")
    cash_receipt = widgets.Text(description="Nº recibo")
    btn_cash_add = widgets.Button(description="Añadir movimiento", button_style="success")
    cash_out = widgets.Output()
    cash_balance_html = widgets.HTML(value="<p>Saldo: —</p>")
    btn_cash_refresh = widgets.Button(description="Actualizar efectivo")
    cash_list = widgets.HTML(value="<p>Sin datos cargados.</p>")

    # --- Documentos ---
    doc_upload = widgets.FileUpload(accept="", multiple=False, description="Seleccionar")
    doc_op_id = widgets.Text(description="Operación ID", placeholder="UUID opcional")
    doc_bank_tx_id = widgets.Text(description="Mov. banca ID", placeholder="ID numérico opcional")
    doc_category = widgets.Text(description="Categoría", placeholder="justificante")
    doc_desc = widgets.Text(description="Descripción")
    btn_doc_upload = widgets.Button(description="Subir", button_style="success")
    btn_doc_list = widgets.Button(description="Listar")
    doc_id = widgets.Text(description="Documento ID", placeholder="UUID")
    btn_doc_download = widgets.Button(description="Descargar / vista previa")
    doc_confirm = widgets.Checkbox(value=False, description="Confirmo eliminación")
    btn_doc_delete = widgets.Button(description="Eliminar", button_style="danger")
    doc_out = widgets.Output()
    doc_list_html = widgets.HTML(value="<p>Sin documentos cargados.</p>")

    # --- Wallets (solo lectura on-chain) ---
    btn_wallet_refresh = widgets.Button(description="Actualizar")
    btn_wallet_sync = widgets.Button(description="Sincronizar ahora", button_style="success")
    wallet_out = widgets.Output()
    wallet_html = widgets.HTML(value="<p>Pulsa Actualizar para cargar las carteras.</p>")

    # --- Banca (Open Banking AIS de solo lectura) ---
    btn_bank_status = widgets.Button(description="Estado AIS")
    btn_bank_auth = widgets.Button(description="Iniciar autorización", button_style="info")
    bank_code = widgets.Text(description="Código SCA", placeholder="code del retorno")
    btn_bank_sync = widgets.Button(description="Completar y sincronizar", button_style="success")
    btn_bank_disconnect = widgets.Button(description="Revocar sesión", button_style="danger")
    bank_statement_upload = widgets.FileUpload(
        accept=".csv,.xlsx", multiple=False, description="Extracto"
    )
    btn_bank_statement_import = widgets.Button(
        description="Importar CSV/XLSX", button_style="success"
    )
    bank_coverage_html = widgets.HTML(value="")
    bank_out = widgets.Output()

    def _render_ops(session: Any) -> None:
        ops = OperationService(session).list_operations(
            operation_type=flt_type.value,
            status=flt_status.value.strip() or None,
            date_from=_date_to_utc(flt_from.value),
            date_to=_date_to_utc(flt_to.value),
            text=flt_text.value.strip() or None,
        )
        if not ops:
            op_list.value = "<p>No hay operaciones que coincidan.</p>"
            return
        rows = "".join(
            "<tr>"
            f"<td>{_esc(o.id)}</td><td>{_esc(o.occurred_at)}</td>"
            f"<td>{_esc(o.operation_type)}</td><td>{_esc(o.status)}</td>"
            f"<td>{_esc(o.eur_amount)}</td><td>{_esc(o.crypto_amount)}</td>"
            f"<td>{_esc(o.asset_id)}</td><td>{_esc(o.commission_pct)}</td>"
            f"<td>{_esc(o.tax_classification)}</td><td>{_esc(o.description)}</td>"
            "</tr>"
            for o in ops
        )
        op_list.value = (
            "<table border='1' cellpadding='4'>"
            "<tr><th>ID</th><th>Fecha UTC</th><th>Tipo</th><th>Estado</th>"
            "<th>EUR</th><th>Cantidad</th><th>Activo ID</th><th>Comisión %</th><th>Clasificación</th><th>Descripción</th></tr>"
            f"{rows}</table>"
        )

    def _render_cash(session: Any) -> None:
        service = CashService(session)
        balance = service.cash_balance()
        cash_balance_html.value = f"<p><b>Saldo efectivo EUR:</b> {_format_decimal(balance)}</p>"
        movements = service.list_movements()
        if not movements:
            cash_list.value = "<p>No hay movimientos de efectivo.</p>"
            return
        rows = "".join(
            "<tr>"
            f"<td>{_esc(m.id)}</td><td>{_esc(m.occurred_at)}</td>"
            f"<td>{_esc(m.direction)}</td><td>{_esc(m.amount_eur)}</td>"
            f"<td>{_esc(m.counterparty_reference)}</td><td>{_esc(m.receipt_number)}</td>"
            f"<td>{_esc(m.operation_id)}</td><td>{_esc(m.description)}</td>"
            "</tr>"
            for m in movements
        )
        cash_list.value = (
            "<table border='1' cellpadding='4'>"
            "<tr><th>ID</th><th>Fecha UTC</th><th>Dirección</th><th>EUR</th>"
            "<th>Referencia</th><th>Recibo</th><th>Operación</th><th>Descripción</th></tr>"
            f"{rows}</table>"
        )

    def _render_docs(session: Any) -> None:
        docs = DocumentService(settings, session).list_documents()
        if not docs:
            doc_list_html.value = "<p>No hay documentos registrados.</p>"
            return
        rows = "".join(
            "<tr>"
            f"<td>{_esc(d.id)}</td><td>{_esc(d.original_filename)}</td>"
            f"<td>{_esc(d.category)}</td><td>{_esc(d.file_size)}</td>"
            f"<td>{_esc(d.sha256[:12])}</td><td>{_esc(d.operation_id)}</td>"
            f"<td>{_esc(d.bank_transaction_id)}</td><td>{_esc(d.description)}</td>"
            "</tr>"
            for d in docs
        )
        doc_list_html.value = (
            "<table border='1' cellpadding='4'>"
            "<tr><th>ID</th><th>Nombre</th><th>Categoría</th><th>Bytes</th>"
            "<th>SHA-256</th><th>Operación</th><th>Mov. banca</th><th>Descripción</th></tr>"
            f"{rows}</table>"
        )

    def _render_wallets(session: Any) -> None:
        data = WalletService(session, settings).overview()
        if not data["wallets"]:
            wallet_html.value = "<p>No hay carteras propias registradas.</p>"
            return
        wallet_rows = "".join(
            "<tr>"
            f"<td>{_esc(w['label'])}</td><td>{_esc(w['network'])}</td>"
            f"<td>{_esc(w['address'])}</td></tr>"
            for w in data["wallets"]
        )
        sync_rows = "".join(
            "<tr>"
            f"<td>{_esc(s['network'])}</td><td>{_esc(s['status'])}</td>"
            f"<td>{_esc(s['start_date'] or '—')}</td>"
            f"<td>{_esc(s['start_block'] if s['start_block'] is not None else '—')}</td>"
            f"<td>{_esc(s['last_completed_block'] if s['last_completed_block'] is not None else '—')}</td>"
            f"<td>{_esc(s['records_inserted'])} / {_esc(s['records_skipped'])}</td>"
            f"<td>{_esc(s['finished_at'] or '—')}</td>"
            f"<td>{_esc(s['error_summary'] or '')}</td></tr>"
            for s in data["sync"]
        )
        balance_rows = "".join(
            "<tr>"
            f"<td>{_esc(b['asset'])}</td><td>{_esc(b['network'])}</td>"
            f"<td>{_format_decimal(b['amount'], 6)}</td></tr>"
            for b in data["balances"]
        )
        movement_rows = "".join(
            "<tr>"
            f"<td>{_esc(m['date'].strftime('%Y-%m-%d %H:%M'))}</td><td>{_esc(m['network'])}</td>"
            f"<td>{_esc(m['wallet'])}</td><td>{_esc(m['direction'])}</td>"
            f"<td>{_format_decimal(m['amount'], 6)}</td><td>{_esc(m['counterparty'])}</td>"
            f"<td>{_esc(m['tx_hash'])}</td></tr>"
            for m in data["movements"]
        )
        balances_html = (
            "<table border='1' cellpadding='4'>"
            "<tr><th>Activo</th><th>Red</th><th>Saldo</th></tr>"
            f"{balance_rows}</table>"
            if balance_rows
            else "<p>Sin saldos: no hay movimientos sincronizados.</p>"
        )
        movements_html = (
            "<table border='1' cellpadding='4'>"
            "<tr><th>Fecha</th><th>Red</th><th>Cartera</th><th>Dirección</th><th>Importe</th>"
            "<th>Contraparte</th><th>Hash de transacción</th></tr>"
            f"{movement_rows}</table>"
            if movement_rows
            else "<p>Sin movimientos sincronizados. Pulsa Sincronizar ahora.</p>"
        )
        wallet_html.value = (
            "<h4>Carteras propias</h4>"
            "<table border='1' cellpadding='4'>"
            "<tr><th>Etiqueta</th><th>Red</th><th>Dirección</th></tr>"
            f"{wallet_rows}</table>"
            "<h4>Estado de la última sincronización</h4>"
            "<table border='1' cellpadding='4'>"
            "<tr><th>Red</th><th>Estado</th><th>Fecha de inicio</th><th>Bloque inicial</th>"
            "<th>Último bloque completado</th><th>Insertados / omitidos</th>"
            "<th>Fin (Europe/Madrid)</th><th>Error</th></tr>"
            f"{sync_rows}</table>"
            "<h4>Saldos por activo y red</h4>"
            f"{balances_html}"
            "<h4>Movimientos recientes</h4>"
            f"{movements_html}"
        )

    def refresh_wallets() -> None:
        with session_scope() as session:
            _render_wallets(session)

    def _refresh_bank_coverage() -> None:
        """Muestra la cobertura de 90 días y bloquea AIS mientras haya hueco."""
        try:
            with session_scope() as session:
                coverage = BankSyncService(session, settings).coverage()
        except Exception as exc:
            bank_coverage_html.value = status_banner(
                f"Error al consultar la cobertura bancaria: {redact_text(str(exc))}", "error"
            )
            return
        requires_csv = coverage.get("requires_csv") is True
        btn_bank_auth.disabled = requires_csv
        btn_bank_sync.disabled = requires_csv
        bank_code.disabled = requires_csv
        bank_coverage_html.value = status_banner(
            str(coverage["message"]), "warning" if requires_csv else "ok"
        )

    def refresh() -> None:
        """Recalcula todas las vistas desde los servicios de dominio."""
        with session_scope() as session:
            summary = AccountingService(session).dashboard_summary()
            asset_rows = "".join(
                "<tr>"
                f"<td>{_esc(code)}</td>"
                f"<td>{_esc(', '.join(f'{chain}: {_format_decimal(amount, 6)}' for chain, amount in info['by_chain'].items()) or '—')}</td>"
                f"<td>{_format_decimal(info['total'], 6)}</td>"
                "</tr>"
                for code, info in summary["crypto_balances"].items()
            )
            asset_table = (
                (
                    "<table border='1' cellpadding='4'>"
                    "<tr><th>Activo</th><th>Por red (chain_id: saldo)</th><th>Total</th></tr>"
                    f"{asset_rows}</table>"
                )
                if asset_rows
                else "<p>Sin movimientos on-chain registrados.</p>"
            )
            dash_metrics.value = (
                "<h4>Resumen (Fase 1)</h4>"
                "<table border='1' cellpadding='4'>"
                f"<tr><td>Saldo Revolut EUR</td><td>{_format_decimal(summary['eur_revolut_balance'])}</td></tr>"
                f"<tr><td>Saldo efectivo EUR</td><td>{_format_decimal(summary['eur_cash_balance'])}</td></tr>"
                f"<tr><td>Operaciones este mes (Europe/Madrid)</td>"
                f"<td>{_esc(summary['operations_this_month'])}</td></tr>"
                f"<tr><td>Sin vincular (banca / blockchain)</td>"
                f"<td>{_esc(summary['unmatched_movements']['bank_transactions'])} / "
                f"{_esc(summary['unmatched_movements']['blockchain_transactions'])}</td></tr>"
                f"<tr><td>Última sincronización</td><td>{_esc(summary['last_sync_status'])}</td></tr>"
                "</table>"
                "<h4>Saldos por activo</h4>"
                f"{asset_table}"
            )
            _render_ops(session)
            _render_cash(session)
            _render_docs(session)
            _render_wallets(session)
        _refresh_bank_coverage()

    def _run(action: Any, output: widgets.Output) -> None:
        try:
            with output:
                output.clear_output(wait=True)
                action()
        except Exception as exc:
            with output:
                output.clear_output(wait=True)
                print("Error:", redact_text(str(exc)))

    def on_refresh(_: Any) -> None:
        _run(refresh, dash_out)

    def on_op_create(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                data = OperationCreate(
                    operation_type=op_type.value,
                    occurred_at=_date_to_utc(op_date.value),  # type: ignore[arg-type]
                    eur_amount=_parse_decimal(op_eur.value, "EUR"),
                    crypto_amount=_parse_decimal(op_crypto.value, "Cantidad"),
                    asset_id=op_asset.value,
                    exchange_rate=_parse_decimal(op_rate.value, "Tipo de cambio"),
                    fee_eur=_parse_decimal(op_fee.value, "Comisión EUR"),
                    fee_crypto=_parse_decimal(op_fee_crypto.value, "Comisión activo"),
                    commission_pct=_parse_decimal(op_commission_pct.value, "Comisión %"),
                    counterparty_id=int(op_counterparty.value)
                    if op_counterparty.value.strip()
                    else None,
                    description=op_desc.value.strip() or None,
                )
                created = OperationService(session).create_operation(data)
                print(f"Operación creada: {created.id}")
            refresh()

        _run(action, op_out)

    def on_op_fx(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                result = FrankfurterFxClient(settings, session).get_rate(op_date.value)
                op_rate.value = str(result["rate"])
                eur = _parse_decimal(op_eur.value, "EUR")
                if eur is not None:
                    quote = quote_commission(
                        eur,
                        result["rate"],
                        _parse_decimal(op_commission_pct.value, "Comisión %"),
                        settings=settings,
                    )
                    op_crypto.value = str(quote["net_asset"])
                    op_fee_crypto.value = str(quote["commission_asset"])
                print(
                    f"Tipo {result['base']}/{result['quote']} {result['date']}: {result['rate']} "
                    f"({result['source']}/{result['provider']})"
                )

        _run(action, op_out)

    def on_op_filter(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                _render_ops(session)

        _run(action, op_out)

    def on_op_review(_: Any) -> None:
        def action() -> None:
            op_id = op_review_id.value.strip()
            if not op_id:
                raise ValueError("Indica el ID de la operación")
            with session_scope() as session:
                OperationService(session).update_operation(
                    op_id,
                    OperationUpdate(tax_classification=op_review_status.value),
                    reason="Clasificación fiscal revisada manualmente",
                )
                print(f"Clasificación actualizada: {op_id} -> {op_review_status.value}")
            refresh()

        _run(action, op_review_out)

    def on_cash_add(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                data = CashMovementCreate(
                    occurred_at=_date_to_utc(cash_date.value),  # type: ignore[arg-type]
                    amount_eur=_parse_decimal(cash_amount.value, "Importe EUR", required=True),  # type: ignore[arg-type]
                    direction=cash_direction.value,
                    counterparty_reference=cash_reference.value.strip() or None,
                    description=cash_desc.value.strip() or None,
                    receipt_number=cash_receipt.value.strip() or None,
                )
                movement = CashService(session).add_movement(data)
                print(f"Movimiento creado: {movement.id}")
            refresh()

        _run(action, cash_out)

    def on_cash_refresh(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                _render_cash(session)

        _run(action, cash_out)

    def _uploaded_bytes(upload: widgets.FileUpload) -> tuple[str, bytes]:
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

    def on_doc_upload(_: Any) -> None:
        def action() -> None:
            name, content = _uploaded_bytes(doc_upload)
            with session_scope() as session:
                doc = DocumentService(settings, session).upload(
                    content,
                    name,
                    operation_id=doc_op_id.value.strip() or None,
                    bank_transaction_id=int(doc_bank_tx_id.value.strip())
                    if doc_bank_tx_id.value.strip()
                    else None,
                    category=doc_category.value.strip() or None,
                    description=doc_desc.value.strip() or None,
                )
                print(f"Documento guardado: {doc.id} ({doc.sha256[:12]})")
            refresh()

        _run(action, doc_out)

    def on_doc_list(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                _render_docs(session)

        _run(action, doc_out)

    def on_doc_download(_: Any) -> None:
        def action() -> None:
            doc_id_value = doc_id.value.strip()
            if not doc_id_value:
                raise ValueError("Indica el ID del documento")
            from IPython.display import FileLink, display

            with session_scope() as session:
                service = DocumentService(settings, session)
                doc = service.get_document(doc_id_value)
                path = service.resolve_path(doc)
                if doc.file_type.lower() in {"txt", "csv"}:
                    print(service.read_preview(doc))
                else:
                    display(FileLink(str(path)))

        _run(action, doc_out)

    def on_doc_delete(_: Any) -> None:
        def action() -> None:
            doc_id_value = doc_id.value.strip()
            if not doc_id_value:
                raise ValueError("Indica el ID del documento")
            with session_scope() as session:
                DocumentService(settings, session).delete_document(
                    doc_id_value, confirm_delete=doc_confirm.value
                )
                print(f"Documento eliminado: {doc_id_value}")
            refresh()

        _run(action, doc_out)

    def on_wallet_refresh(_: Any) -> None:
        _run(refresh_wallets, wallet_out)

    def _print_wallet_outcome(outcome: dict[str, Any]) -> None:
        label = outcome.get("network", outcome.get("chain_id"))
        line = f"{label}: {outcome['status']}"
        if outcome.get("records_inserted") is not None:
            inserted, skipped = outcome["records_inserted"], outcome["records_skipped"]
            line += f" (insertados {inserted}, omitidos {skipped})"
        if outcome.get("error_summary"):
            line += f" · {outcome['error_summary']}"
        print(line)

    def on_wallet_sync(_: Any) -> None:
        def action() -> None:
            # Una sesión por red: cada lote y cada fallo se confirman dentro de WalletService.
            # Un error de una red se muestra y no detiene las demás.
            with session_scope() as session:
                chain_ids = WalletService(session, settings).active_chain_ids()
            for chain_id in chain_ids:
                try:
                    with session_scope() as session:
                        outcome = WalletService(session, settings).sync_chain(chain_id)
                    _print_wallet_outcome(outcome)
                except Exception as exc:
                    print(f"{chain_id}: error · {redact_text(str(exc))}")
                refresh_wallets()

        _run(action, wallet_out)

    btn_refresh.on_click(on_refresh)
    btn_wallet_refresh.on_click(on_wallet_refresh)
    btn_wallet_sync.on_click(on_wallet_sync)
    btn_op_create.on_click(on_op_create)
    btn_op_fx.on_click(on_op_fx)
    btn_op_filter.on_click(on_op_filter)
    btn_op_review.on_click(on_op_review)
    btn_cash_add.on_click(on_cash_add)
    btn_cash_refresh.on_click(on_cash_refresh)
    btn_doc_upload.on_click(on_doc_upload)
    btn_doc_list.on_click(on_doc_list)
    btn_doc_download.on_click(on_doc_download)
    btn_doc_delete.on_click(on_doc_delete)

    def _bank_action(action: Any) -> None:
        _run(action, bank_out)

    def on_bank_status(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                status = BankSyncService(session, settings).status()
                print("Estado AIS:", status)

        _bank_action(action)

    bank_auth_state: dict[str, Any] = {"callback": None}

    def _close_bank_callback() -> None:
        """Cierra el servidor de retorno abierto, si lo hay, antes de abrir otro."""
        previous = bank_auth_state["callback"]
        bank_auth_state["callback"] = None
        if previous is not None:
            previous.close()

    def _finish_bank_local(callback: Any, timeout: float) -> None:
        """Espera el retorno en segundo plano y completa la sincronización con el ``code``.

        Solo asigna la salida de ``bank_out`` y llama a ``refresh``. Un error del banco o el
        vencimiento del plazo no crean sesión; el campo de código SCA sigue como respaldo.
        """
        try:
            code = callback.wait_code(timeout)
            with session_scope() as session:
                result = BankSyncService(session, settings).complete_and_sync(code)
            with bank_out:
                bank_out.clear_output(wait=True)
                print("Sincronización AIS:", result["sync"])
        except Exception as exc:
            with bank_out:
                bank_out.clear_output(wait=True)
                print("Error:", redact_text(str(exc)))
        finally:
            callback.close()
            if bank_auth_state["callback"] is callback:
                bank_auth_state["callback"] = None
        refresh()

    def on_bank_auth(_: Any) -> None:
        _close_bank_callback()

        def action() -> None:
            with session_scope() as session:
                result = BankSyncService(session, settings).start_local_authorization()
            callback = result["callback"]
            bank_auth_state["callback"] = callback
            print(
                "El navegador mostrará un aviso de certificado autofirmado la primera vez: "
                "acéptelo para completar el retorno."
            )
            print("Abre esta URL para autorizar Revolut:", result.get("url"))
            print("Esperando el retorno local. Si no llega, use el campo de código SCA.")
            threading.Thread(
                target=_finish_bank_local,
                args=(callback, result["timeout_seconds"]),
                name="bank-local-callback",
                daemon=True,
            ).start()

        _bank_action(action)

    def on_bank_sync(_: Any) -> None:
        def action() -> None:
            code = bank_code.value.strip()
            if not code:
                raise ValueError("Pega el código SCA del retorno")
            with session_scope() as session:
                result = BankSyncService(session, settings).complete_and_sync(code)
                print("Sincronización AIS:", result["sync"])
            refresh()

        _bank_action(action)

    def on_bank_disconnect(_: Any) -> None:
        def action() -> None:
            with session_scope() as session:
                BankSyncService(session, settings).disconnect()
                print("Sesión AIS revocada")

        _bank_action(action)

    def on_bank_statement_import(_: Any) -> None:
        def action() -> None:
            name, content = _uploaded_bytes(bank_statement_upload)
            with session_scope() as session:
                result = BankSyncService(session, settings).import_statement(content, name)
                print("Extracto importado:", result)
            refresh()

        _bank_action(action)

    btn_bank_status.on_click(on_bank_status)
    btn_bank_auth.on_click(on_bank_auth)
    btn_bank_sync.on_click(on_bank_sync)
    btn_bank_disconnect.on_click(on_bank_disconnect)
    btn_bank_statement_import.on_click(on_bank_statement_import)

    dashboard_tab = widgets.VBox([dash_metrics, btn_refresh, dash_out], layout={"padding": "8px"})
    operations_tab = widgets.VBox(
        [
            _panel(
                "Alta de operación",
                widgets.HBox([op_type, op_date]),
                widgets.HBox([op_eur, op_asset, op_crypto, op_rate]),
                widgets.HBox([op_fee, op_fee_crypto, op_commission_pct, btn_op_fx]),
                widgets.HBox([op_desc, op_counterparty]),
                btn_op_create,
                op_out,
            ),
            _panel(
                "Listado y filtros",
                widgets.HBox([flt_type, flt_status, flt_from, flt_to, flt_text]),
                btn_op_filter,
                op_list,
            ),
            _panel(
                "Clasificación fiscal manual",
                widgets.HBox([op_review_id, op_review_status]),
                btn_op_review,
                op_review_out,
            ),
        ]
    )
    banking_tab = widgets.VBox(
        [
            bank_coverage_html,
            _panel(
                "Revolut vía Open Banking AIS (solo lectura, €0/mes)",
                widgets.HBox([btn_bank_status, btn_bank_auth, btn_bank_disconnect]),
                widgets.HBox([bank_code, btn_bank_sync]),
                bank_out,
            ),
            _panel(
                "Importación de extractos CSV/XLSX",
                widgets.HBox([bank_statement_upload, btn_bank_statement_import]),
            ),
        ],
        layout={"padding": "8px"},
    )
    wallets_tab = widgets.VBox(
        [
            _panel(
                "Wallets (solo lectura, Base y Polygon PoS)",
                widgets.HBox([btn_wallet_sync, btn_wallet_refresh]),
                wallet_out,
                wallet_html,
            ),
        ],
        layout={"padding": "8px"},
    )
    cash_tab = widgets.VBox(
        [
            _panel(
                "Nuevo movimiento de efectivo",
                widgets.HBox([cash_date, cash_amount, cash_direction]),
                widgets.HBox([cash_reference, cash_desc, cash_receipt]),
                btn_cash_add,
                cash_out,
            ),
            widgets.HBox([cash_balance_html, btn_cash_refresh]),
            cash_list,
        ],
        layout={"padding": "8px"},
    )
    reconciliation_tab = _info_panel(
        "Conciliación",
        "Fase 4",
        "El emparejamiento entre extractos, efectivo y eventos blockchain "
        "se implementará en Fase 4; no se sugieren coincidencias inventadas.",
    )
    taxation_tab = _info_panel(
        "Fiscalidad",
        "Fase 5",
        "El cálculo de lotes y eventos fiscales requiere verificar fuentes "
        "oficiales antes de implementarse en Fase 5.",
    )
    documents_tab = widgets.VBox(
        [
            _panel(
                "Cargar documento",
                doc_upload,
                widgets.HBox([doc_op_id, doc_bank_tx_id, doc_category, doc_desc]),
                btn_doc_upload,
            ),
            _panel(
                "Consultar y gestionar",
                widgets.HBox([doc_id, btn_doc_download]),
                widgets.HBox([doc_confirm, btn_doc_delete]),
                btn_doc_list,
                doc_list_html,
            ),
            doc_out,
        ]
    )

    children = [
        dashboard_tab,
        operations_tab,
        banking_tab,
        wallets_tab,
        cash_tab,
        reconciliation_tab,
        taxation_tab,
        documents_tab,
    ]
    titles = [
        "Dashboard",
        "Operaciones",
        "Banca",
        "Wallets",
        "Efectivo",
        "Conciliación",
        "Fiscalidad",
        "Documentos",
    ]
    tab.children = children
    for index, title in enumerate(titles):
        tab.set_title(index, title)

    tab.refresh = refresh  # type: ignore[attr-defined]
    return tab


def show_dashboard(settings: Settings | None = None) -> widgets.Tab:
    """Devuelve el tablero; Jupyter lo muestra una sola vez como resultado de la celda."""
    return build_dashboard(settings)
