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
from decimal import ROUND_HALF_UP, Decimal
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

_SOURCE_LABEL = {"bank": "banco", "cash": "efectivo", "chain": "on-chain"}
_PERIODS = [("Día", "day"), ("Semana ISO", "week"), ("Mes", "month"), ("Año", "year")]
_DEFAULT_CANCEL_REASON = "Baja de enlace de transferencia"
_FORM_CODE = "ENLACE_NO_VALIDO"
_FILTER_CODE = "FILTRO_NO_VALIDO"
_HEADERS_LINKS = [
    "Id",
    "Fecha",
    "Entrada EUR",
    "Salida EUR",
    "Tanto efectivo %",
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
    "Tipo aplicado",
    "Fuente",
]
_CANCEL_LABEL = "Dar de baja"
_CANCEL_ARMED_LABEL = "Confirmar baja · pulsa de nuevo"
_ABORT_LABEL = "Cancelar"
_HEADERS_SUMMARY = [
    "Id",
    "Fecha",
    "Tanto efectivo %",
    "Beneficio EUR",
    "Estado",
    "Nota",
]
_HEADERS_BALANCES = ["Cuenta", "Valor EUR"]
_ID_PLACEHOLDER = "banco:3 · efectivo:3 · on-chain:46 · o solo el número"
_NO_TYPE = "sin tipo"
_OPTION_SEP = " · "
_HEADERS_PERIODS = [
    "Periodo",
    "Recibido EUR",
    "Enviado EUR",
    "Beneficio EUR",
    "Beneficio %",
    "Transacciones",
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


def _parse_date(text: str, field: str) -> date | None:
    value = text.strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(f"{field}: fecha no válida, use AAAA-MM-DD", code=_FILTER_CODE) from exc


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
        _row(["Banco EUR (último saldo AIS)", _num(summary["eur_bank"])]),
        _row(["Efectivo EUR", _num(summary["eur_cash"])]),
    ]
    for wallet in summary["wallets"]:
        rows.append(_row([_wallet_cell(wallet), _num(wallet["eur_total"])]))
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


def _eur_label(value: Decimal | None) -> str:
    """Valor EUR de un candidato: dos decimales con sufijo, o «sin tipo» si no hay tipo local."""
    if value is None:
        return _NO_TYPE
    return f"{Decimal(value):.2f}".replace(".", ",") + " EUR"


def _full_id(leg: dict[str, Any]) -> str:
    """Identificador completo de un movimiento de un enlace, con el prefijo de origen."""
    return f"{_SOURCE_LABEL.get(leg['source_kind'], leg['source_kind'])}:{leg['source_id']}"


def _option_label(row: dict[str, Any]) -> str:
    """Opción del desplegable: id exacto, cuenta y valor EUR separados por el separador común."""
    return _OPTION_SEP.join([row["id"], _esc(row["cuenta"]), _eur_label(row["valor_eur"])])


def _leg_detail(leg: dict[str, Any]) -> tuple[str, str]:
    """Tipo aplicado a un movimiento, con su origen; sin inventar valores."""
    parts: list[str] = []
    if leg["fx_rate_eur_usd"] is not None:
        parts.append(f"EUR/USD {_num(leg['fx_rate_eur_usd'])}")
    if leg["fx_rate_date"] is not None:
        parts.append(f"fecha efectiva {leg['fx_rate_date'].isoformat()}")
    applied = " · ".join(parts) or "—"
    source = leg["fx_source"] or "—"
    if leg["fx_provider"]:
        source = f"{source} ({leg['fx_provider']})"
    return applied, source


def _efectivo_pct(profit: Decimal | None, eur_out: Decimal | None) -> str:
    """Tanto efectivo: beneficio ÷ salida EUR × 100, dos decimales, negativo en pérdida.

    Sin beneficio o sin salida no hay cifra («sin valor»); una salida cero tampoco la tiene.
    """
    if profit is None or eur_out is None:
        return "sin valor"
    if eur_out == 0:
        return "sin valor"
    pct = (Decimal(profit) / Decimal(eur_out) * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return _num(pct)


def _link_status(link: dict[str, Any]) -> str:
    """Estado de una celda: dado de baja, cartera inactiva u ok (RF-45: sin estado pendiente)."""
    if not link["is_active"]:
        return "dado de baja"
    if link["wallet_inactive"]:
        return "cartera inactiva"
    return "ok"


def render_link_legs(link: dict[str, Any]) -> str:
    """Movimientos de un enlace: sentido, origen, identificador, importe, activo, valor EUR y tipo."""
    rows = []
    for leg in link["legs"]:
        applied, source = _leg_detail(leg)
        rows.append(
            _row(
                [
                    _sentido(leg["side"]),
                    _SOURCE_LABEL.get(leg["source_kind"], leg["source_kind"]),
                    f"#{leg['source_id']}",
                    _num(leg["amount"]),
                    leg["asset_code"],
                    _num(leg["eur_value"]),
                    applied,
                    source,
                ]
            )
        )
    reason = _STATUS_REASON.get(_link_status(link))
    banner = status_banner(reason, "warning") if reason else ""
    return f"{banner}{table_html(_HEADERS_LEGS, rows)}"


def render_link_summary(link: dict[str, Any]) -> str:
    """Resumen del enlace elegido: id, fecha, tanto efectivo, beneficio, estado y nota."""
    status = _link_status(link)
    row = _row(
        [
            link["id"],
            link["link_date"].isoformat(),
            _efectivo_pct(link["profit_eur"], link["eur_out"]),
            _num(link["profit_eur"]),
            status,
            link["notes"] or "—",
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
            _num(link["eur_in"]),
            _num(link["eur_out"]),
            _efectivo_pct(link["profit_eur"], link["eur_out"]),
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
    """Tabla de un periodo (RF-44): una fila por bucket y una fila «Total» con los agregados."""
    if not result["buckets"]:
        return empty_state("Sin enlaces activos en este periodo.")

    def cells(row: dict[str, Any]) -> list[Any]:
        return [
            row["key"],
            _num(row["eur_in"]),
            _num(row["eur_out"]),
            _num(row["profit_eur"]),
            _efectivo_pct(row["profit_eur"], row["eur_out"]),
            row["links"],
        ]

    rows = [_row(cells(bucket)) for bucket in result["buckets"]]
    totals = dict(result["totals"], key="Total")
    rows.append(_row(cells(totals)))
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
    # Un aviso por sección: si una falla, las demás siguen cargando (RF-44, aislamiento).
    balance_error = widgets.HTML(value="")
    candidates_error = widgets.HTML(value="")
    links_error = widgets.HTML(value="")
    periods_error = widgets.HTML(value="")
    filter_from = widgets.Text(description="Desde", placeholder="AAAA-MM-DD")
    filter_to = widgets.Text(description="Hasta", placeholder="AAAA-MM-DD")
    filter_inactive = widgets.Checkbox(value=False, description="Incluir dados de baja")
    btn_apply = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    links_view = widgets.VBox()
    period_select = widgets.Dropdown(options=_PERIODS, value="month", description="Periodicidad")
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
    form_notes = widgets.Text(
        description="Nota", placeholder="Opcional, sin NIF, DNI, NIE ni IBAN (máx. 500)"
    )

    in_id = widgets.Combobox(
        description="Entrada", placeholder=_ID_PLACEHOLDER, ensure_option=False
    )
    out_id = widgets.Combobox(
        description="Salida", placeholder=_ID_PLACEHOLDER, ensure_option=False
    )

    btn_save = widgets.Button(
        description="Guardar enlace", icon="save", style=button_style("primary")
    )
    btn_new = widgets.Button(description="Nuevo", style=button_style("neutral"))
    form_view = widgets.HTML(value="")

    state: dict[str, Any] = {
        "editing": None,
        "rows": [],
        "selected": None,
        "cancel_armed": False,
    }

    def _on_pick(field: widgets.Combobox, change: dict[str, Any]) -> None:
        """Al elegir una opción deja solo el id exacto anterior al primer separador."""
        text = change["new"]
        if text not in field.options:
            return
        field.value = text.split(_OPTION_SEP, 1)[0]

    def _refresh_candidates() -> None:
        """Opciones del desplegable: los 10 candidatos más recientes del lado, sin resolver."""
        with _session() as session:
            service = TransferLinkService(session, settings)
            options = {
                side: [_option_label(row) for row in service.list_candidate_details(side)]
                for side in ("incoming", "outgoing")
            }
        in_id.options = options["incoming"]
        out_id.options = options["outgoing"]

    def _refresh_links() -> None:
        flt = TransferLinkFilter(
            date_from=_parse_date(filter_from.value, "Desde"),
            date_to=_parse_date(filter_to.value, "Hasta"),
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
        """Tabla del periodo elegido en el selector (RF-44); solo ese periodo."""
        period = period_select.value
        date_from = _parse_date(filter_from.value, "Desde")
        date_to = _parse_date(filter_to.value, "Hasta")
        with _session() as session:
            result = aggregate_profit(session, period, date_from=date_from, date_to=date_to)
        periods_view.value = render_periods(period, result)

    def _refresh_balances() -> None:
        with _session() as session:
            summary = AccountOverviewService(session, settings).summary()
        balance_view.value = render_balances(summary)

    def _seccion(aviso: widgets.HTML, accion: str, recargar: Callable[[], None]) -> None:
        """Ejecuta una sección con su propio aviso; un fallo no detiene las demás."""
        aviso.value = ""
        try:
            recargar()
        except Exception as exc:
            aviso.value = render_error(exc, accion)

    def _refresh_all() -> None:
        """Recalcula cada sección por separado: saldos, candidatos, listado y periodos."""
        _seccion(balance_error, "cargar los saldos", _refresh_balances)
        _seccion(candidates_error, "cargar los candidatos", _refresh_candidates)
        _seccion(links_error, "cargar los enlaces", _refresh_links)
        _seccion(periods_error, "calcular el resultado por periodo", _refresh_periods)

    def _clear_form() -> None:
        state["editing"] = None
        form_title.value = "<h4>Nuevo enlace</h4>"
        form_notes.value = ""
        in_id.value = ""
        out_id.value = ""
        btn_save.description = "Guardar enlace"

    def _leg(text: str, field: str, side: str) -> LinkLegInput:
        with _session() as session:
            result = TransferLinkService(session, settings).resolve_candidate_id(side, text)
        resolution = result["resolution"]
        if resolution is None:
            matches = [str(row["id"]) for row in result["matches"]]
            if matches:
                raise DomainError(
                    f"{field}: el número coincide con varios movimientos, escriba uno de estos "
                    f"ids: {_OPTION_SEP.join(matches)}",
                    code=_FORM_CODE,
                )
            raise DomainError(
                f"{field}: escriba un id válido o elija una opción del desplegable",
                code=_FORM_CODE,
            )
        kind, source_id = resolution
        return LinkLegInput(source_kind=kind, source_id=source_id)

    def _form_data() -> TransferLinkCreate:
        return TransferLinkCreate(
            incoming=_leg(in_id.value, "Entrada", "incoming"),
            outgoing=_leg(out_id.value, "Salida", "outgoing"),
            notes=form_notes.value,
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
                    service.update_link(state["editing"], data)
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
        form_notes.value = link["notes"]
        in_id.value = _full_id(legs["incoming"])
        out_id.value = _full_id(legs["outgoing"])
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
        _seccion(links_error, "aplicar los filtros", _refresh_links)
        _seccion(periods_error, "aplicar los filtros", _refresh_periods)

    def _on_period(_change: dict[str, Any]) -> None:
        _seccion(periods_error, "calcular el periodo", _refresh_periods)

    btn_apply.on_click(_on_apply)
    period_select.observe(_on_period, names="value")
    in_id.observe(lambda change: _on_pick(in_id, change), names="value")
    out_id.observe(lambda change: _on_pick(out_id, change), names="value")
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
            balance_error,
            widgets.HTML(value="<h4>Enlaces de transferencia</h4>"),
            widgets.HBox([filter_from, filter_to]),
            widgets.HBox([filter_inactive, btn_apply]),
            links_view,
            links_error,
            widgets.HTML(value="<h4>Detalle del enlace</h4>"),
            link_actions,
            link_summary_view,
            detail_view,
            action_view,
            widgets.HTML(value="<h4>Alta y corrección</h4>"),
            candidates_error,
            form_title,
            widgets.HBox([in_id, out_id]),
            widgets.HBox([form_notes, btn_save, btn_new]),
            form_view,
            widgets.HTML(value="<h4>Resultado por periodo</h4>"),
            period_select,
            periods_view,
            periods_error,
        ],
        layout={"padding": "8px"},
    )


def show_accounts_hub(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el cuaderno; Jupyter lo muestra como resultado de la celda."""
    return build_accounts_hub(settings)
