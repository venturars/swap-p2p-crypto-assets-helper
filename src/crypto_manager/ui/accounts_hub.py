"""Cuaderno de cuentas: saldos, enlaces de transferencia y resultado por periodo.

Solo presenta lo que devuelven los servicios ``AccountOverviewService``, ``TransferLinkService``
y ``aggregate_profit``. No importa ``models``, ``banking``, ``blockchain`` ni ``web3``. Los
importes, tipos y precios son ``Decimal`` de extremo a extremo; ninguno pasa por ``float``.
Los errores se muestran saneados con ``error_message``. El resultado es caja operativa, no el
cálculo fiscal FIFO de la Fase 5.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.accounting.link_pnl import aggregate_profit
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.account_overview import AccountOverviewService
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import (
    LinkLegInput,
    TransferLinkCreate,
    TransferLinkFilter,
)
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.ui.errors import error_message
from crypto_manager.ui.theme import (
    PALETTE,
    button_style,
    empty_state,
    header,
    status_banner,
    style_tag,
    table_html,
)

_LINK_KINDS = [("Transferencia propia", "own_transfer"), ("P2P con contraparte", "p2p")]
_FEE_MODES = [("Importe fijo EUR", "fixed_eur"), ("Porcentaje de la salida", "pct_outgoing")]
_SOURCE_LABEL = {"bank": "banco", "cash": "efectivo", "chain": "on-chain"}
_PERIODS = [("Día", "day"), ("Semana ISO", "week"), ("Mes", "month"), ("Año", "year")]
_DEFAULT_REASON = "Corrección de enlace de transferencia"
_DEFAULT_CANCEL_REASON = "Baja de enlace de transferencia"
_FORM_CODE = "ENLACE_NO_VALIDO"
_FILTER_CODE = "FILTRO_NO_VALIDO"
_HEADERS_LINKS = [
    "Id",
    "Fecha",
    "Tipo",
    "Entrada EUR",
    "Salida EUR",
    "Comisión %",
    "Beneficio EUR",
    "Estado",
]
_STATUS_REASON = {
    "dado de baja": "Dado de baja: no suma en los periodos.",
    "cartera inactiva": "Cartera inactiva: una cartera de este enlace está inactiva.",
}
_LINKS_COLUMNS = " ".join(["auto"] * (len(_HEADERS_LINKS) + 1))
_HEADERS_LEGS = [
    "Sentido",
    "Origen",
    "Identificador",
    "Importe",
    "Activo",
    "Valor EUR",
    "Tipo o precio aplicado",
    "Fuente",
]
_CANCEL_LABEL = "Dar de baja"
_CANCEL_ARMED_LABEL = "Confirmar baja · pulsa de nuevo"
_ABORT_LABEL = "Cancelar"
_HEADERS_SUMMARY = [
    "Id",
    "Fecha",
    "Tipo",
    "Contraparte",
    "Comisión %",
    "Beneficio EUR",
    "Estado",
]
_HEADERS_BALANCES = ["Cuenta", "Unidades", "Valor EUR"]
_HEADERS_PERIODS = [
    "Periodo",
    "Recibido EUR",
    "Enviado EUR",
    "Comisiones EUR",
    "Beneficio EUR",
    "Valorados",
    "Pendientes",
]


def _esc(value: Any) -> str:
    """Escapa cualquier valor antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _num(value: Decimal | int | None) -> str:
    """Importe tal cual está en el servicio; «sin valor» si falta."""
    if value is None:
        return "sin valor"
    return format(Decimal(value), "f")


def _row(cells: list[Any]) -> str:
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _sentido(direction: str) -> str:
    return "entrada" if direction == "incoming" else "salida"


def _source(kind: str, source_id: int) -> str:
    return f"{_SOURCE_LABEL.get(kind, kind)} #{source_id}"


def _optional(text: str) -> str | None:
    stripped = text.strip()
    return stripped or None


def _parse_date(text: str, field: str) -> date | None:
    value = text.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(f"{field}: fecha no válida, use AAAA-MM-DD", code=_FILTER_CODE) from exc


def _parse_decimal(text: str, field: str) -> Decimal | None:
    """Número con coma o punto decimal, siempre como ``Decimal``; vacío devuelve ``None``."""
    value = text.strip().replace(",", ".")
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError(f"{field}: número no válido", code=_FORM_CODE) from exc
    if not amount.is_finite():
        raise DomainError(f"{field}: número no válido", code=_FORM_CODE)
    return amount


def _wallet_cell(wallet: dict[str, Any]) -> str:
    """Etiqueta de cartera; si está incompleta, indica cuántos tokens no tienen valor EUR."""
    label = f"Wallet · {wallet['label']}"
    pending = wallet["pending_tokens"]
    if wallet["complete"]:
        return label
    noun = "token" if pending == 1 else "tokens"
    return f"{label} · incompleta: {pending} {noun} sin valor EUR"


def render_balances(summary: dict[str, Any]) -> str:
    """Saldos de banco, efectivo y una fila por cartera, con el tipo vigente y el aviso de incompletas."""
    rows = [
        _row(["Banco EUR (último saldo AIS)", "", _num(summary["eur_bank"])]),
        _row(["Efectivo EUR", "", _num(summary["eur_cash"])]),
    ]
    for wallet in summary["wallets"]:
        rows.append(_row([_wallet_cell(wallet), "", _num(wallet["eur_total"])]))
    table = table_html(_HEADERS_BALANCES, rows)
    fx = summary["fx"]
    if fx is None:
        fx_line = status_banner(
            "Sin tipo EUR/USD vigente: las stablecoins USD quedan sin valor.", "warning"
        )
    else:
        fx_line = (
            f'<p class="cm-balance">Tipo EUR/USD {_esc(_num(fx["rate"]))} del '
            f"{_esc(fx['date'].isoformat())} · origen {_esc(fx['source'])}</p>"
        )
    total = (
        f'<p class="cm-balance"><strong>Total EUR:</strong> {_esc(_num(summary["eur_total"]))}</p>'
    )
    incomplete = ""
    if not summary["eur_total_complete"]:
        incomplete = status_banner(
            "Hay wallets con tokens sin valor EUR: el total no los incluye.", "warning"
        )
    return f"{table}{fx_line}{total}{incomplete}"


def _candidate_label(row: dict[str, Any]) -> str:
    return (
        f"{row['local_date'].isoformat()} · {_sentido(row['direction'])} · "
        f"{row['asset_code']} · pendiente {_num(row['remaining'])} · "
        f"{_source(row['source_kind'], row['source_id'])}"
    )


def _leg_detail(leg: dict[str, Any]) -> tuple[str, str]:
    """Tipo o precio aplicado a una pata, con su origen; sin inventar valores."""
    parts: list[str] = []
    if leg["usd_price"] is not None:
        parts.append(f"precio {_num(leg['usd_price'])} USD/ud")
    if leg["fx_rate_eur_usd"] is not None:
        parts.append(f"EUR/USD {_num(leg['fx_rate_eur_usd'])}")
    if leg["fx_rate_date"] is not None:
        parts.append(f"fecha efectiva {leg['fx_rate_date'].isoformat()}")
    applied = " · ".join(parts) or "—"
    source = leg["fx_source"] or "—"
    if leg["fx_provider"]:
        source = f"{source} ({leg['fx_provider']})"
    return applied, source


def _fee_pct(profit: Decimal | None, eur_out: Decimal | None) -> str:
    """Tanto efectivo del enlace: beneficio ÷ salida EUR × 100, dos decimales, negativo en pérdida."""
    if profit is None or eur_out is None:
        return "pendiente"
    if eur_out == 0:
        return "sin valor"
    pct = (Decimal(profit) / Decimal(eur_out) * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return _num(pct)


def _link_status(link: dict[str, Any]) -> str:
    """Estado de una celda: el primero que aplique entre dado de baja, cartera inactiva, pendiente u ok."""
    if not link["is_active"]:
        return "dado de baja"
    if link["wallet_inactive"]:
        return "cartera inactiva"
    return "pendiente" if link["status"] == "pendiente" else "ok"


def render_link_legs(link: dict[str, Any]) -> str:
    """Patas de un enlace: sentido, origen, identificador, importe, activo, valor EUR y tipo."""
    rows = []
    for leg in link["legs"]:
        applied, source = _leg_detail(leg)
        rows.append(
            _row(
                [
                    _sentido(leg["side"]),
                    _SOURCE_LABEL.get(leg["source_kind"], leg["source_kind"]),
                    f"#{leg['source_id']}",
                    _num(leg["amount_linked"]),
                    leg["asset_code"],
                    _num(leg["eur_value"]) if leg["valuation_status"] == "ok" else "pendiente",
                    applied,
                    source,
                ]
            )
        )
    reason = _STATUS_REASON.get(_link_status(link))
    banner = status_banner(reason, "warning") if reason else ""
    return f"{banner}{table_html(_HEADERS_LEGS, rows)}"


def render_link_summary(link: dict[str, Any]) -> str:
    """Resumen del enlace elegido: id, fecha, tipo, contraparte (solo P2P), comisión, beneficio y estado."""
    is_p2p = link["link_kind"] == "p2p"
    status = _link_status(link)
    row = _row(
        [
            link["id"],
            link["link_date"].isoformat(),
            "P2P" if is_p2p else "propia",
            (link["counterparty_alias"] or "—") if is_p2p else "—",
            _fee_pct(link["profit_eur"], link["eur_out"]),
            _num(link["profit_eur"]),
            status,
        ]
    )
    reason = _STATUS_REASON.get(status)
    banner = status_banner(reason, "warning") if reason else ""
    return f"{banner}{table_html(_HEADERS_SUMMARY, [row])}"


def render_links(
    rows: list[dict[str, Any]],
    selected: int | None = None,
    on_select: Callable[[int], None] | None = None,
) -> widgets.GridBox:
    """Rejilla de enlaces: un botón de selección por fila activa y el estado unificado.

    La fila elegida se resalta. Los enlaces dados de baja muestran el botón deshabilitado.
    """
    if not rows:
        empty = widgets.HTML(value=empty_state("No hay enlaces que cumplan los criterios."))
        return widgets.GridBox([empty], layout=widgets.Layout(grid_template_columns="auto"))
    children: list[widgets.Widget] = [widgets.HTML(value="")]
    children += [widgets.HTML(value=f"<strong>{_esc(h)}</strong>") for h in _HEADERS_LINKS]
    for link in rows:
        is_selected = link["id"] == selected
        style = f"background: {PALETTE['selected_bg']};" if is_selected else ""
        button = widgets.Button(
            description="Seleccionado" if is_selected else "Seleccionar",
            disabled=not link["is_active"],
            style=button_style("selected" if is_selected else "neutral"),
        )
        if on_select is not None and link["is_active"]:
            button.on_click(lambda _b, lid=link["id"]: on_select(lid))
        children.append(button)
        values = [
            link["id"],
            link["link_date"].isoformat(),
            "P2P" if link["link_kind"] == "p2p" else "propia",
            _num(link["eur_in"]),
            _num(link["eur_out"]),
            _fee_pct(link["profit_eur"], link["eur_out"]),
            _num(link["profit_eur"]),
            _link_status(link),
        ]
        children += [
            widgets.HTML(value=f'<div style="padding: 6px 8px; {style}">{_esc(v)}</div>')
            for v in values
        ]
    return widgets.GridBox(
        children,
        layout=widgets.Layout(grid_template_columns=_LINKS_COLUMNS, grid_gap="0 8px"),
    )


def render_periods(period: str, result: dict[str, Any]) -> str:
    """Tabla de un periodo con sus buckets y una fila de totales."""
    if not result["buckets"]:
        return empty_state("Sin enlaces activos en este periodo.")

    def cells(bucket: dict[str, Any]) -> list[Any]:
        return [
            bucket["key"],
            _num(bucket["eur_in"]),
            _num(bucket["eur_out"]),
            _num(bucket["fee_eur"]),
            _num(bucket["profit_eur"]),
            bucket["links"],
            bucket["pending"],
        ]

    rows = [_row(cells(bucket)) for bucket in result["buckets"]]
    rows.append(_row(["Total"] + cells(result["totals"])[1:]))
    labels = {key: label for label, key in _PERIODS}
    label = labels.get(period, period)
    return f"<h4>{_esc(label)}</h4>{table_html(_HEADERS_PERIODS, rows)}"


def render_error(exc: Exception, action: str = "completar la operación") -> str:
    """Error saneado en un banner; sin importes ni datos de contraparte."""
    return status_banner(f"Error al {action}: {error_message(exc)}", "error")


def build_accounts_hub(settings: Settings | None = None) -> widgets.VBox:
    """Construye el cuaderno: saldos, alta y corrección de enlaces, listado y periodos.

    Cada acción abre su propia sesión y delega en los servicios. Un error se muestra saneado y
    no deja cifras parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session
            session.commit()

    balance_view = widgets.HTML(value="")
    filter_from = widgets.Text(description="Desde", placeholder="AAAA-MM-DD")
    filter_to = widgets.Text(description="Hasta", placeholder="AAAA-MM-DD")
    filter_kind = widgets.Dropdown(
        options=[("Todos", None), *_LINK_KINDS], value=None, description="Tipo"
    )
    filter_pending = widgets.Checkbox(value=False, description="Solo pendientes")
    filter_inactive = widgets.Checkbox(value=False, description="Incluir dados de baja")
    btn_apply = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    links_view = widgets.VBox()
    periods_view = widgets.HTML(value="")
    link_summary_view = widgets.HTML(value="")
    detail_view = widgets.HTML(value="")
    btn_cancel = widgets.Button(
        description=_CANCEL_LABEL, icon="ban", style=button_style("deactivate")
    )
    btn_abort = widgets.Button(
        description=_ABORT_LABEL,
        icon="times",
        style=button_style("neutral"),
        layout=widgets.Layout(display="none"),
    )
    btn_edit = widgets.Button(
        description="Corregir seleccionado",
        icon="edit",
        style=button_style("neutral"),
        layout=widgets.Layout(width="max-content"),
    )
    action_view = widgets.HTML(value="")

    form_title = widgets.HTML(value="<h4>Nuevo enlace</h4>")
    form_kind = widgets.Dropdown(options=_LINK_KINDS, value="own_transfer", description="Tipo")
    form_alias = widgets.Text(description="Alias", placeholder="Solo para P2P")
    form_fee_mode = widgets.Dropdown(options=_FEE_MODES, value="fixed_eur", description="Comisión")
    form_fee_value = widgets.Text(description="Valor", placeholder="0.00")
    form_date = widgets.Text(description="Fecha", placeholder="AAAA-MM-DD, vacío = la más tardía")
    form_reason = widgets.Text(description="Motivo", placeholder="Opcional, solo en corrección")

    in_select = widgets.Dropdown(options=[], description="Entrada")
    in_amount = widgets.Text(description="Importe", placeholder="0.00")
    in_fx = widgets.Text(description="EUR/USD", placeholder="solo stablecoin sin tipo")
    in_price = widgets.Text(description="Precio USD", placeholder="solo cripto no stablecoin")
    out_select = widgets.Dropdown(options=[], description="Salida")
    out_amount = widgets.Text(description="Importe", placeholder="0.00")
    out_fx = widgets.Text(description="EUR/USD", placeholder="solo stablecoin sin tipo")
    out_price = widgets.Text(description="Precio USD", placeholder="solo cripto no stablecoin")

    btn_save = widgets.Button(
        description="Guardar enlace", icon="save", style=button_style("primary")
    )
    btn_new = widgets.Button(description="Nuevo", style=button_style("neutral"))
    form_view = widgets.HTML(value="")

    state: dict[str, Any] = {
        "editing": None,
        "candidates": {"incoming": [], "outgoing": []},
        "rows": [],
        "selected": None,
        "cancel_armed": False,
    }

    def _candidate_options(side: str, extra: dict[str, Any] | None = None) -> list[tuple[str, Any]]:
        options = [
            (_candidate_label(row), (row["source_kind"], row["source_id"]))
            for row in state["candidates"][side]
        ]
        if extra is not None:
            key = (extra["source_kind"], extra["source_id"])
            if key not in [value for _label, value in options]:
                options.append((f"En este enlace · {_source(*key)}", key))
        return options

    def _refresh_candidates() -> None:
        with _session() as session:
            service = TransferLinkService(session, settings)
            state["candidates"] = {
                "incoming": service.list_candidates("incoming"),
                "outgoing": service.list_candidates("outgoing"),
            }
        in_select.options = _candidate_options("incoming")
        out_select.options = _candidate_options("outgoing")

    def _refresh_links() -> None:
        flt = TransferLinkFilter(
            link_kind=filter_kind.value,
            date_from=_parse_date(filter_from.value, "Desde"),
            date_to=_parse_date(filter_to.value, "Hasta"),
            only_pending=filter_pending.value,
            include_inactive=filter_inactive.value,
        )
        with _session() as session:
            rows = TransferLinkService(session, settings).list_links(flt)
        state["rows"] = rows
        selectable = [row["id"] for row in rows if row["is_active"]]
        if state["selected"] not in selectable:
            state["selected"] = selectable[0] if selectable else None
        _disarm()
        _render_links()
        _show_detail(state["selected"])

    def _render_links() -> None:
        grid = render_links(state["rows"], state["selected"], _select)
        links_view.children = [grid]

    def _disarm() -> None:
        """Quita el armado de la baja: el segundo clic vuelve a exigir el primero."""
        state["cancel_armed"] = False
        btn_cancel.description = _CANCEL_LABEL
        btn_abort.layout.display = "none"

    def _select(link_id: int) -> None:
        """Marca la fila, la resalta y actualiza el detalle; no realiza ninguna acción."""
        _disarm()
        state["selected"] = link_id
        _render_links()
        _show_detail(link_id)

    def _show_detail(link_id: int | None) -> None:
        if link_id is None:
            link_summary_view.value = empty_state("Sin enlace seleccionado.")
            detail_view.value = ""
            return
        with _session() as session:
            link = TransferLinkService(session, settings).get_link(link_id)
        link_summary_view.value = render_link_summary(link)
        detail_view.value = render_link_legs(link)

    def _refresh_periods() -> None:
        date_from = _parse_date(filter_from.value, "Desde")
        date_to = _parse_date(filter_to.value, "Hasta")
        with _session() as session:
            results = [
                (
                    label,
                    period,
                    aggregate_profit(session, period, date_from=date_from, date_to=date_to),
                )
                for label, period in _PERIODS
            ]
        periods_view.value = "".join(render_periods(period, res) for _l, period, res in results)

    def _refresh_balances() -> None:
        with _session() as session:
            summary = AccountOverviewService(session, settings).summary()
        balance_view.value = render_balances(summary)

    def _refresh_all() -> None:
        """Recalcula saldos, candidatos, listado y periodos desde la base local."""
        try:
            _refresh_balances()
            _refresh_candidates()
            _refresh_links()
            _refresh_periods()
        except Exception as exc:
            action_view.value = render_error(exc, "actualizar el cuaderno")

    def _clear_form() -> None:
        state["editing"] = None
        form_title.value = "<h4>Nuevo enlace</h4>"
        form_kind.value = "own_transfer"
        form_alias.value = ""
        form_fee_mode.value = "fixed_eur"
        form_fee_value.value = ""
        form_date.value = ""
        form_reason.value = ""
        in_select.value = None
        in_amount.value = ""
        in_fx.value = ""
        in_price.value = ""
        out_select.value = None
        out_amount.value = ""
        out_fx.value = ""
        out_price.value = ""
        btn_save.description = "Guardar enlace"

    def _on_pick(side: str, amount_widget: widgets.Text) -> Any:
        """Al elegir un movimiento, propone su importe pendiente; la persona puede cambiarlo."""

        def handler(change: dict[str, Any]) -> None:
            if change["name"] != "value" or change["new"] is None:
                return
            for row in state["candidates"][side]:
                if (row["source_kind"], row["source_id"]) == change["new"]:
                    amount_widget.value = _num(row["remaining"])
                    return

        return handler

    def _leg(select_value: Any, amount: str, fx: str, price: str, field: str) -> LinkLegInput:
        if select_value is None:
            raise DomainError(f"{field}: seleccione un movimiento", code=_FORM_CODE)
        kind, source_id = select_value
        parsed_amount = _parse_decimal(amount, f"{field} importe")
        if parsed_amount is None:
            raise DomainError(f"{field}: importe obligatorio", code=_FORM_CODE)
        return LinkLegInput(
            source_kind=kind,
            source_id=source_id,
            amount=parsed_amount,
            manual_fx_rate=_parse_decimal(fx, f"{field} EUR/USD"),
            manual_usd_price=_parse_decimal(price, f"{field} precio USD"),
        )

    def _form_data() -> TransferLinkCreate:
        return TransferLinkCreate(
            link_kind=form_kind.value,
            counterparty_alias=_optional(form_alias.value),
            fee_mode=form_fee_mode.value,
            fee_value=_parse_decimal(form_fee_value.value, "Comisión") or Decimal("0"),
            link_date=_parse_date(form_date.value, "Fecha"),
            incoming=_leg(in_select.value, in_amount.value, in_fx.value, in_price.value, "Entrada"),
            outgoing=_leg(
                out_select.value, out_amount.value, out_fx.value, out_price.value, "Salida"
            ),
        )

    def _on_save(_button: widgets.Button) -> None:
        try:
            data = _form_data()
            with _session() as session:
                service = TransferLinkService(session, settings)
                if state["editing"] is None:
                    service.create_link(data)
                    done = "Enlace registrado."
                else:
                    reason = _optional(form_reason.value) or _DEFAULT_REASON
                    service.update_link(state["editing"], data, reason)
                    done = "Corrección registrada."
        except Exception as exc:
            form_view.value = render_error(exc, "guardar el enlace")
            return
        _clear_form()
        form_view.value = status_banner(done, "ok")
        _refresh_all()

    def _on_edit(_button: widgets.Button) -> None:
        link_id = state["selected"]
        if link_id is None:
            action_view.value = status_banner("Seleccione un enlace para corregir.", "warning")
            return
        try:
            with _session() as session:
                link = TransferLinkService(session, settings).get_link(link_id)
        except Exception as exc:
            action_view.value = render_error(exc, "cargar el enlace")
            return
        legs = {leg["side"]: leg for leg in link["legs"]}
        state["editing"] = link_id
        form_title.value = f"<h4>Corregir enlace {_esc(link_id)}</h4>"
        form_kind.value = link["link_kind"]
        form_alias.value = link["counterparty_alias"] or ""
        form_fee_mode.value = link["fee_mode"]
        form_fee_value.value = _num(link["fee_value"])
        form_date.value = link["link_date"].isoformat()
        form_reason.value = ""
        in_select.options = _candidate_options("incoming", legs["incoming"])
        out_select.options = _candidate_options("outgoing", legs["outgoing"])
        in_select.value = (legs["incoming"]["source_kind"], legs["incoming"]["source_id"])
        out_select.value = (legs["outgoing"]["source_kind"], legs["outgoing"]["source_id"])
        in_amount.value = _num(legs["incoming"]["amount_linked"])
        out_amount.value = _num(legs["outgoing"]["amount_linked"])
        in_fx.value = ""
        in_price.value = ""
        out_fx.value = ""
        out_price.value = ""
        btn_save.description = "Guardar corrección"
        form_view.value = ""

    def _on_cancel(_button: widgets.Button) -> None:
        """Primer clic arma la baja; el segundo da de baja el enlace seleccionado."""
        link_id = state["selected"]
        if link_id is None:
            _disarm()
            action_view.value = status_banner("Seleccione un enlace para dar de baja.", "warning")
            return
        if not state["cancel_armed"]:
            state["cancel_armed"] = True
            btn_cancel.description = _CANCEL_ARMED_LABEL
            btn_abort.layout.display = ""
            return
        try:
            with _session() as session:
                TransferLinkService(session, settings).deactivate_link(
                    link_id, confirm=True, reason=_DEFAULT_CANCEL_REASON
                )
        except Exception as exc:
            _disarm()
            action_view.value = render_error(exc, "dar de baja el enlace")
            return
        _disarm()
        action_view.value = status_banner(
            "Enlace dado de baja; sus movimientos vuelven a ser candidatos.", "ok"
        )
        _refresh_all()

    def _on_abort(_button: widgets.Button) -> None:
        """Desarma la baja armada; no toca el enlace ni llama al servicio."""
        _disarm()

    def _on_new(_button: widgets.Button) -> None:
        _clear_form()
        form_view.value = ""

    def _on_apply(_button: widgets.Button) -> None:
        try:
            _refresh_links()
            _refresh_periods()
        except Exception as exc:
            links_view.children = [widgets.HTML(value=render_error(exc, "aplicar los filtros"))]

    in_select.observe(_on_pick("incoming", in_amount), names="value")
    out_select.observe(_on_pick("outgoing", out_amount), names="value")
    btn_apply.on_click(_on_apply)
    btn_edit.on_click(_on_edit)
    btn_cancel.on_click(_on_cancel)
    btn_abort.on_click(_on_abort)
    btn_save.on_click(_on_save)
    btn_new.on_click(_on_new)

    _refresh_all()
    link_actions = widgets.HBox([btn_cancel, btn_abort, btn_edit])
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(value=header("Cuentas", "EUR · cripto · enlaces · caja operativa")),
            widgets.HTML(value="<h4>Saldos</h4>"),
            balance_view,
            widgets.HTML(value="<h4>Enlaces de transferencia</h4>"),
            widgets.HBox([filter_from, filter_to, filter_kind]),
            widgets.HBox([filter_pending, filter_inactive, btn_apply]),
            links_view,
            widgets.HTML(value="<h4>Detalle del enlace</h4>"),
            link_actions,
            link_summary_view,
            detail_view,
            action_view,
            widgets.HTML(value="<h4>Alta y corrección</h4>"),
            form_title,
            widgets.HBox([form_kind, form_alias]),
            widgets.HBox([form_fee_mode, form_fee_value, form_date]),
            widgets.HTML(value="<p>Entrada</p>"),
            widgets.HBox([in_select, in_amount]),
            widgets.HBox([in_fx, in_price]),
            widgets.HTML(value="<p>Salida</p>"),
            widgets.HBox([out_select, out_amount]),
            widgets.HBox([out_fx, out_price]),
            form_reason,
            widgets.HBox([btn_save, btn_new]),
            form_view,
            widgets.HTML(value="<h4>Resultado por periodo</h4>"),
            periods_view,
        ],
        layout={"padding": "8px"},
    )


def show_accounts_hub(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el cuaderno; Jupyter lo muestra como resultado de la celda."""
    return build_accounts_hub(settings)
