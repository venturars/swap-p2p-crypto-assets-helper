"""Centro de transferencias: calculadora, emparejamiento y secciones de envío informativas.

Raíz de composición del cuaderno `transfers_hub.ipynb`. Presenta lo devuelto por los servicios:
`AccountOverviewService` y `WalletService` para las patas, `quote_change` para el cálculo,
`BankSyncService`/`WalletService` para la sincronización, `CashService` para el alta manual y
`TransferLinkService` para los candidatos y el enlace. Las secciones «Envío por transferencia
bancaria» y «Envío desde wallet» son explicativas: muestran cómo se hace una transferencia desde
el banco o desde la wallet propia y listan los movimientos ya registrados con filtro y paginación;
sus pies sincronizan de solo lectura antes de recargar, y una red fallida muestra su error
saneado sin banner de éxito ni recarga, sin enviar dinero ni firmar transacciones. No importa
`models`, `banking`, `blockchain` ni `web3`. La calculadora es orientativa: sus cifras no se
guardan ni se copian al enlace, que conserva la valoración real de cada movimiento, y la pantalla
muestra la fuente de donde sale el tipo aplicado. Los errores salen saneados por `error_message`
y los resúmenes de fallo de sincronización, por `mask_urls`. Importes, tipos y precios son
`Decimal` de extremo a extremo.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.accounting.prices import quote_change
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.account_overview import AccountOverviewService
from crypto_manager.operations.catalog import CatalogService
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import (
    BankTransactionFilter,
    CashMovementCreate,
    LinkLegInput,
    TransferLinkCreate,
    WalletTransactionFilter,
)
from crypto_manager.operations.service import BankSyncService, CashService, WalletService
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.ui.errors import error_message, mask_urls
from crypto_manager.ui.formatting import (
    format_eur,
    format_number,
    format_plain,
    format_sync_counters,
)
from crypto_manager.ui.theme import (
    FILTER_FIELD_CLASS,
    FILTER_GROUP_CLASS,
    FILTER_ROW_CLASS,
    JOIN_ACTIVE_CLASS,
    JOIN_CLASS,
    JOIN_ITEM_CLASS,
    button_style,
    empty_state,
    field_style,
    header,
    status_banner,
    style_tag,
    table_html,
)

_CALC_CODE = "CALCULO_NO_VALIDO"
_CASH_CODE = "ALTA_NO_VALIDA"
_LINK_CODE = "ENLACE_NO_VALIDO"
_BANK_LEG = "Banco EUR"
_CASH_LEG = "Efectivo EUR"
_EMPTY_CANDIDATE = "sin candidatos"
_OPTION_SEP = " · "
_SENTIDO = {"incoming": "entrada", "outgoing": "salida"}
_SIDE_LABEL = {"incoming": "Entrada", "outgoing": "Salida"}
_CASH_SIDES = [("Entrada", "incoming"), ("Salida", "outgoing")]
_AVISO_ORIENTATIVO = (
    "Cálculo orientativo: la cotización y las cifras de la calculadora no se guardan. "
    "El enlace registra la valoración real de cada movimiento."
)
_HEADERS_QUOTE = ["Concepto", "Valor"]
_HEADERS_LEGS = ["Sentido", "Movimiento", "Importe", "Activo", "Valor EUR", "Tipo aplicado"]
_HEADERS_BANK_LIST = ["Fecha", "Sentido", "Importe EUR", "Contraparte", "Descripción"]
_HEADERS_WALLET_LIST = ["Fecha", "Sentido", "Importe", "Activo", "Red", "Contraparte"]
# Campos de la calculadora y de los formularios: ancho común para que las filas alineen.
_FIELD_LAYOUT = widgets.Layout(width="420px")
# Campos de filtro de los listados: el ancho estándar de los exploradores.
_FILTER_FIELD_LAYOUT = widgets.Layout(width="300px")
# Paginación de los listados de envío: el criterio de los exploradores, 10 filas y ventana de 5.
_PAGE_SIZE = 10
_PAGE_WINDOW = 5
_FILTRO_CODE = "FILTRO_NO_VALIDO"
_LIST_DIRECTIONS = [("Todos", None), ("Entradas", "incoming"), ("Salidas", "outgoing")]


def _esc(value: Any) -> str:
    """Escapa cualquier valor antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _num(value: Decimal | int | None) -> str:
    """Importe en formato español: punto de millar y coma decimal; «sin valor» si falta."""
    return "sin valor" if value is None else format_number(value)


def _row(cells: list[Any]) -> str:
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _eur_label(value: Decimal | None) -> str:
    """Valor EUR de un candidato: dos decimales con sufijo, o «sin tipo» si no hay tipo local."""
    if value is None:
        return "sin tipo"
    return format_eur(value) + " EUR"


def _abbrev(address: str) -> str:
    return f"{address[:6]}…{address[-4:]}"


def _parse_date(text: str, field: str, code: str) -> date:
    value = text.strip()
    if not value:
        raise DomainError(f"{field} obligatoria, use AAAA-MM-DD", code=code)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DomainError(f"{field}: fecha no válida, use AAAA-MM-DD", code=code) from exc


def _optional_date(text: str, field: str, code: str) -> date | None:
    """Fecha opcional de los filtros: vacía devuelve `None`, lo demás va por `_parse_date`."""
    return _parse_date(text, field, code) if text.strip() else None


def _parse_amount(text: str, code: str) -> Decimal:
    """Importe con coma o punto decimal, siempre como ``Decimal``; nunca pasa por ``float``."""
    value = text.strip().replace(",", ".")
    if not value:
        raise DomainError("Importe obligatorio", code=code)
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("Importe no válido", code=code) from exc
    if not amount.is_finite():
        raise DomainError("Importe no válido", code=code)
    return amount


def _parse_commission_pct(text: str) -> Decimal | None:
    """Porcentaje escrito a mano convertido a fracción; vacío deja el valor por defecto."""
    value = text.strip().removesuffix("%").replace(",", ".")
    if not value:
        return None
    try:
        pct = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError(
            "Comisión no válida: escriba un porcentaje, por ejemplo 2,5", code=_CALC_CODE
        ) from exc
    if not pct.is_finite():
        raise DomainError("Comisión no válida", code=_CALC_CODE)
    return pct / 100


def _midnight_utc(day: date) -> datetime:
    """Medianoche UTC del día indicado, igual que el alta de efectivo del explorador."""
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _optional(text: str) -> str | None:
    return text.strip() or None


def _filter_row(*controls: widgets.Widget, campos: bool = True) -> widgets.HBox:
    """Fila de filtros alineada; con ``campos`` marca cada control con la clase de campo del tema."""
    if campos:
        for control in controls:
            control.add_class(FILTER_FIELD_CLASS)
    fila = widgets.HBox(list(controls))
    fila.add_class(FILTER_ROW_CLASS)
    return fila


def render_error(exc: Exception, action: str = "completar la operación") -> str:
    """Error saneado en un banner; sin importes ni datos de contraparte."""
    return status_banner(f"Error al {action}: {error_message(exc)}", "error")


def _red_fallida(results: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Primera red devuelta `failed` por `sync_wallet`; `None` si ninguna quedó en fallo."""
    return next((entry for entry in results if str(entry.get("status")) == "failed"), None)


def _resumen_fallo(red: dict[str, Any]) -> str:
    """Resumen de fallo de una red, saneado con `mask_urls`: no expone el endpoint del RPC."""
    return mask_urls(str(red.get("error_summary") or "fallo sin resumen"))


def _pct_text(pct: Decimal) -> str:
    """Comisión aplicada como porcentaje legible, p. ej. «2,5 %»."""
    return f"{format_plain(Decimal(pct) * 100)} %"


def _pct_plain(pct: Decimal) -> str:
    """Porcentaje sin ceros sobrantes y con coma decimal, para el campo de entrada."""
    return format_plain(pct)


def _fuentes_texto(from_source: str | None, to_source: str | None) -> str:
    """Texto de la fila «Fuente»: las fuentes del tipo sin repetirlas.

    Sin fuentes (las dos patas son EUR) dice que el euro se valora por sí mismo, sin fuente
    externa; si no, enlista las fuentes no nulas distintas separadas por el separador común.
    """
    fuentes = list(dict.fromkeys(source for source in (from_source, to_source) if source))
    if not fuentes:
        return "EUR se valora por sí mismo, sin fuente externa"
    return _OPTION_SEP.join(fuentes)


def render_quote(from_label: str, to_label: str, result: dict[str, Any]) -> str:
    """Resultado de la calculadora: ingreso, envío, salida, comisión en EUR, tipo con par y fuente.

    El ingreso repite el importe introducido con su activo, tal cual lo devolvió el servicio.
    No pinta el aviso orientativo: ese es un aviso fijo de la pantalla y solo aparece una vez.
    """
    rows = [
        _row(["Ingreso", _esc(from_label)]),
        _row(["Ingreso", f"{_num(result['amount'])} {_esc(result['from_symbol'])}"]),
        _row(["Envío", _esc(to_label)]),
        _row(["Salida", _num(result["net_asset"])]),
        _row(
            [
                "Comisión",
                f"{_num(result['commission_eur'])} EUR ({_pct_text(result['commission_pct'])})",
            ]
        ),
        _row(
            [
                "Tipo",
                f"{_num(result['rate'])} {_esc(result['from_symbol'])}/{_esc(result['to_symbol'])}",
            ]
        ),
        _row(
            [
                "Fuente",
                _esc(_fuentes_texto(result["from_source"], result["to_source"])),
            ]
        ),
    ]
    return f'<div class="cm-card">{table_html(_HEADERS_QUOTE, rows)}</div>'


def render_link_legs(link: dict[str, Any]) -> str:
    """Valoración guardada de cada pata del enlace; no pinta cifras de la calculadora."""
    rows = []
    for leg in link["legs"]:
        applied = "—"
        if leg["fx_rate_eur_usd"] is not None:
            applied = f"EUR/USD {_num(leg['fx_rate_eur_usd'])}"
            if leg["fx_rate_date"] is not None:
                applied = f"{applied} · {_esc(leg['fx_rate_date'].isoformat())}"
        rows.append(
            _row(
                [
                    _SENTIDO.get(leg["side"], leg["side"]),
                    f"{leg['source_kind']}:{leg['source_id']}",
                    _num(leg["amount"]),
                    leg["asset_code"],
                    _num(leg["eur_value"]),
                    applied,
                ]
            )
        )
    return f'<div class="cm-card">{table_html(_HEADERS_LEGS, rows)}</div>'


def _bank_list_row(row: dict[str, Any]) -> str:
    """Fila del listado bancario: fecha, sentido, importe, contraparte y descripción."""
    return _row(
        [
            row["booking_date"],
            _SENTIDO.get(row["direction"], row["direction"]),
            _num(row["amount_eur"]),
            row["counterparty_name"] or "—",
            row["description"] or "—",
        ]
    )


def _wallet_list_row(row: dict[str, Any]) -> str:
    """Fila del listado on-chain: fecha, sentido, importe, activo, red y contraparte abreviada."""
    moment: datetime | None = row.get("occurred_at")
    counterparty = row["to_address"] if row["direction"] == "enviada" else row["from_address"]
    return _row(
        [
            moment.strftime("%Y-%m-%d %H:%M") if moment is not None else "—",
            "enviada" if row["direction"] == "enviada" else "recibida",
            _num(row["amount"]),
            row["asset"],
            row["network"],
            _abbrev(counterparty) if counterparty else "—",
        ]
    )


def _montar_paginacion(
    state: dict[str, Any],
    list_view: widgets.HTML,
    page_view: widgets.HTML,
    pagination_box: widgets.HBox,
    headers: list[str],
    render_row: Callable[[dict[str, Any]], str],
    empty_message: str,
) -> Callable[[], None]:
    """Devuelve la función que pinta la página actual de un listado con filtro.

    Diez filas por página con ventana de cinco botones, el patrón de `bank_explorer.py`. El
    estado vacío se pinta con `empty_state` y sin controles de paginación (CB-04). El estado
    recibe las filas en ``rows`` y el índice de página en ``page``.
    """

    def _go_to_page(page: int) -> None:
        state["page"] = page
        _render_page()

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

    def _render_page() -> None:
        rows = state["rows"]
        if not rows:
            list_view.value = empty_state(empty_message)
            page_view.value = ""
            pagination_box.children = []
            return
        pages = max(1, -(-len(rows) // _PAGE_SIZE))
        state["page"] = min(max(state["page"], 0), pages - 1)
        start = state["page"] * _PAGE_SIZE
        current = rows[start : start + _PAGE_SIZE]
        tabla = table_html(headers, [render_row(r) for r in current])
        list_view.value = f'<div class="cm-card">{tabla}</div>'
        page_view.value = f"<p>Página {format_number(state['page'] + 1)} de {format_number(pages)} · {format_number(len(rows))} filas</p>"
        pagination_box.children = _pagination_buttons(pages)

    return _render_page


def build_transfers_hub(settings: Settings | None = None) -> widgets.VBox:
    """Construye el centro de transferencias con sus seis secciones.

    Cada acción abre su propia `Session` corta y delega en los servicios. El cálculo de la
    calculadora usa clientes frescos sin `Session`: no escribe en la base de datos. Un error se
    muestra saneado y no deja cifras parciales. Cambiar a mano un selector de pata o de
    candidato borra los resultados cálidos; las recargas que la propia pantalla provoca no.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session
            session.commit()

    # `bulk` está activo mientras una recarga propia cambia opciones y valores de los selectores:
    # los observers de limpieza no borran entonces el aviso de la acción que disparó la recarga.
    state: dict[str, Any] = {
        "legs": {},
        "candidates": {"incoming": {}, "outgoing": {}},
        "bulk": False,
    }

    # -- Calculadora ---------------------------------------------------------------------------
    amount_text = widgets.Text(
        description="Importe",
        placeholder="100.00",
        layout=_FIELD_LAYOUT,
        style=field_style(),
    )
    from_dd = widgets.Dropdown(
        description="Ingreso", options=[], layout=_FIELD_LAYOUT, style=field_style()
    )
    to_dd = widgets.Dropdown(
        description="Envío", options=[], layout=_FIELD_LAYOUT, style=field_style()
    )
    commission_text = widgets.Text(
        description="Comisión %",
        value=_pct_plain(settings.default_commission_pct * 100),
        layout=_FIELD_LAYOUT,
        style=field_style(),
    )
    btn_calc = widgets.Button(
        description="Calcular", icon="calculator", style=button_style("primary")
    )
    legs_error = widgets.HTML(value="")
    calc_view = widgets.HTML(value="")
    calc_notice = widgets.HTML(value=status_banner(_AVISO_ORIENTATIVO, "warning"))

    # -- Sincronización -------------------------------------------------------------------------
    btn_bank = widgets.Button(
        description="Sincronizar banco", icon="bank", style=button_style("primary")
    )
    btn_wallet = widgets.Button(
        description="Sincronizar wallet", icon="refresh", style=button_style("neutral")
    )
    btn_all = widgets.Button(
        description="Sincronizar todo", icon="magic", style=button_style("neutral")
    )
    refresh_view = widgets.HTML(value="")

    # -- Alta manual en efectivo -----------------------------------------------------------------
    cash_date = widgets.Text(
        description="Fecha",
        placeholder="AAAA-MM-DD",
        layout=_FIELD_LAYOUT,
        style=field_style(),
    )
    cash_direction = widgets.Dropdown(
        description="Sentido", options=_CASH_SIDES, style=field_style()
    )
    cash_amount = widgets.Text(
        description="Importe EUR",
        placeholder="50.00",
        layout=_FIELD_LAYOUT,
        style=field_style(),
    )
    cash_description = widgets.Text(
        description="Descripción", placeholder="Opcional", style=field_style()
    )
    btn_cash = widgets.Button(description="Dar de alta", icon="plus", style=button_style("primary"))
    cash_view = widgets.HTML(value="")

    # -- Emparejamiento --------------------------------------------------------------------------
    candidates_error = widgets.HTML(value="")
    in_dd = widgets.Dropdown(
        description="Entrada", options=[], layout=_FIELD_LAYOUT, style=field_style()
    )
    out_dd = widgets.Dropdown(
        description="Salida", options=[], layout=_FIELD_LAYOUT, style=field_style()
    )
    link_notes = widgets.Text(
        description="Nota",
        placeholder="Opcional, sin NIF, DNI, NIE ni IBAN (máx. 500)",
        style=field_style(),
    )
    btn_link = widgets.Button(
        description="Crear enlace", icon="link", style=button_style("primary")
    )
    link_view = widgets.HTML(value="")

    # -- Envío por transferencia bancaria ----------------------------------------------------------
    bank_text = widgets.Text(
        description="Texto",
        placeholder="Descripción o contraparte",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    bank_date_from = widgets.Text(
        description="Desde",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    bank_date_to = widgets.Text(
        description="Hasta",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    bank_direction = widgets.Dropdown(
        description="Sentido",
        options=_LIST_DIRECTIONS,
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    btn_bank_filter = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    btn_bank_clear = widgets.Button(description="Limpiar", style=button_style("neutral"))
    bank_error = widgets.HTML(value="")
    bank_pagination = widgets.HBox(layout=widgets.Layout(width="auto", margin="0 0 8px 0"))
    bank_pagination.add_class(JOIN_CLASS)
    bank_page_view = widgets.HTML(value="")
    bank_list_view = widgets.HTML(value="")
    btn_refresh_bank = widgets.Button(
        description="Sincronizar listado",
        icon="refresh",
        style=button_style("neutral"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    bank_state: dict[str, Any] = {"rows": [], "page": 0, "filter": BankTransactionFilter()}
    bank_howto = widgets.HTML(
        value=(
            "<p>Para enviar una transferencia bancaria, hazla desde tu banco: abre la aplicación o "
            "la web del banco y emite una transferencia SEPA al IBAN del destinatario. Este cuaderno "
            "no ejecuta transferencias: abajo se listan los movimientos bancarios ya registrados por "
            "la sincronización de solo lectura, con filtro y paginación.</p>"
        )
    )
    # Filas de filtro agrupadas por función: selección, texto, fechas y acciones.
    bank_filters = widgets.VBox(
        [
            _filter_row(bank_direction),
            _filter_row(bank_text),
            _filter_row(bank_date_from, bank_date_to),
            _filter_row(btn_bank_filter, btn_bank_clear, campos=False),
        ]
    )
    bank_filters.add_class(FILTER_GROUP_CLASS)

    # -- Envío desde wallet -------------------------------------------------------------------------
    wallet_dd = widgets.Dropdown(
        description="Cartera",
        options=[("sin carteras", None)],
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    wallet_counterparty = widgets.Text(
        description="Contraparte",
        placeholder="Dirección parcial",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    wallet_asset = widgets.Text(
        description="Activo", placeholder="USDC", layout=_FILTER_FIELD_LAYOUT, style=field_style()
    )
    wallet_date_from = widgets.Text(
        description="Desde",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    wallet_date_to = widgets.Text(
        description="Hasta",
        placeholder="AAAA-MM-DD",
        layout=_FILTER_FIELD_LAYOUT,
        style=field_style(),
    )
    btn_wallet_filter = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    btn_wallet_clear = widgets.Button(description="Limpiar", style=button_style("neutral"))
    wallet_error = widgets.HTML(value="")
    wallet_pagination = widgets.HBox(layout=widgets.Layout(width="auto", margin="0 0 8px 0"))
    wallet_pagination.add_class(JOIN_CLASS)
    wallet_page_view = widgets.HTML(value="")
    wallet_list_view = widgets.HTML(value="")
    btn_refresh_wallet = widgets.Button(
        description="Sincronizar listado",
        icon="refresh",
        style=button_style("neutral"),
        layout=widgets.Layout(width="auto", flex="0 0 auto"),
    )
    wallet_state: dict[str, Any] = {
        "rows": [],
        "page": 0,
        "filter": WalletTransactionFilter(),
        "bulk": False,
    }
    wallet_howto = widgets.HTML(
        value=(
            "<p>Para enviar desde tu wallet, abre el monedero, selecciona el activo, indica la "
            "dirección de destino y confirma firmando con tu clave privada. Esta aplicación no firma "
            "ni envía transacciones: abajo se listan las transferencias on-chain ya sincronizadas de "
            "la cartera elegida, con filtro y paginación.</p>"
        )
    )
    # Filas de filtro agrupadas por función: selección, texto, fechas y acciones.
    wallet_filters = widgets.VBox(
        [
            _filter_row(wallet_dd),
            _filter_row(wallet_counterparty, wallet_asset),
            _filter_row(wallet_date_from, wallet_date_to),
            _filter_row(btn_wallet_filter, btn_wallet_clear, campos=False),
        ]
    )
    wallet_filters.add_class(FILTER_GROUP_CLASS)

    # -- Cargas ----------------------------------------------------------------------------------

    def _wallet_label(row: dict[str, Any]) -> str:
        """Etiqueta de la cartera como la pinta el resumen de cuentas: alias o dirección abreviada."""
        alias = (row["label"] or "").strip()
        return alias or _abbrev(row["address"])

    def _refresh_legs() -> None:
        """Opciones de las dos patas: banco, efectivo y cartera·red·token de las wallets activas."""
        with _session() as session:
            summary = AccountOverviewService(session, settings).summary()
            overview = WalletService(session, settings).overview()
            tokens = CatalogService(session).list_catalog()["tokens"]
        symbols = {
            token["asset_code"]: token["symbol"].strip().upper()
            for token in tokens
            if token["symbol"].strip()
        }
        wallet_ids = {wallet["label"]: wallet["id"] for wallet in summary["wallets"]}
        balances_by_chain: dict[int, list[dict[str, Any]]] = {}
        for balance in overview["balances"]:
            balances_by_chain.setdefault(balance["chain_id"], []).append(balance)
        legs: dict[str, dict[str, Any]] = {
            _BANK_LEG: {"symbol": "EUR", "wallet_id": None, "chain_id": None, "network": None},
            _CASH_LEG: {"symbol": "EUR", "wallet_id": None, "chain_id": None, "network": None},
        }
        for row in overview["wallets"]:
            label = _wallet_label(row)
            for balance in balances_by_chain.get(row["chain_id"], []):
                symbol = symbols.get(balance["asset"])
                if symbol is None:
                    # Token sin mapeo de símbolo en el catálogo: queda fuera de la calculadora.
                    continue
                option = _OPTION_SEP.join(["Wallet", label, row["network"], symbol])
                legs[option] = {
                    "symbol": symbol,
                    "wallet_id": wallet_ids.get(label),
                    "chain_id": row["chain_id"],
                    "network": row["network"],
                }
        state["legs"] = legs
        options = list(legs)
        # `bulk`: cambiar opciones y valores es recarga propia, no un cambio manual del selector.
        state["bulk"] = True
        try:
            for dropdown in (from_dd, to_dd):
                dropdown.options = options
                if dropdown.value not in legs:
                    dropdown.value = _BANK_LEG
            # Las dos patas no pueden quedar en la misma opción; el destino apunta a la primera cartera.
            if to_dd.value == from_dd.value:
                wallet_leg = next(
                    (key for key in options if key not in (_BANK_LEG, _CASH_LEG)), None
                )
                to_dd.value = wallet_leg or (_CASH_LEG if from_dd.value == _BANK_LEG else _BANK_LEG)
        finally:
            state["bulk"] = False

    def _candidate_option(row: dict[str, Any]) -> str:
        """Opción del desplegable: id exacto, cuenta y valor EUR separados por el separador común."""
        return _OPTION_SEP.join([row["id"], _esc(row["cuenta"]), _eur_label(row["valor_eur"])])

    def _refresh_candidates() -> None:
        """Opciones de candidatos por lado: los más recientes, sin resolver."""
        with _session() as session:
            service = TransferLinkService(session, settings)
            rows = {side: service.list_candidate_details(side) for side in ("incoming", "outgoing")}
        for side in ("incoming", "outgoing"):
            state["candidates"][side] = {_candidate_option(row): row["id"] for row in rows[side]}
        # `bulk`: cambiar opciones y valores es recarga propia, no un cambio manual del selector.
        state["bulk"] = True
        try:
            for dropdown, side in ((in_dd, "incoming"), (out_dd, "outgoing")):
                options = list(state["candidates"][side]) or [_EMPTY_CANDIDATE]
                previous = dropdown.value
                dropdown.options = options
                dropdown.value = previous if previous in options else options[0]
        finally:
            state["bulk"] = False

    def _seccion(aviso: widgets.HTML, accion: str, recargar: Callable[[], None]) -> None:
        """Ejecuta una carga con su propio aviso; un fallo no detiene las demás secciones."""
        aviso.value = ""
        try:
            recargar()
        except Exception as exc:
            aviso.value = render_error(exc, accion)

    def _reload_loaded_views() -> None:
        _seccion(legs_error, "cargar las patas del cambio", _refresh_legs)
        _seccion(candidates_error, "cargar los candidatos", _refresh_candidates)
        # CB-04: una sincronización reaplica el filtro de cada listado y vuelve a la primera página.
        _seccion(bank_error, "recargar los movimientos bancarios", _reload_bank_list)
        _seccion(wallet_error, "cargar las carteras propias", _refresh_wallet_options)
        _seccion(wallet_error, "recargar las transferencias de la cartera", _reload_wallet_list)

    # -- Limpieza por selector ---------------------------------------------------------------------

    def _on_pick(_change: dict[str, Any]) -> None:
        """Cambio manual de selector: borra resultados y avisos cálidos, conserva el fijo.

        Vacía la salida de la calculadora, los mensajes de sincronización, el resultado del
        emparejamiento y los errores de carga. No toca el aviso orientativo fijo ni las opciones
        de los selectores. Con `bulk` activo (recarga propia) no borra nada: el aviso de la
        acción que disparó la recarga sigue visible.
        """
        if state["bulk"]:
            return
        calc_view.value = ""
        refresh_view.value = ""
        link_view.value = ""
        legs_error.value = ""
        candidates_error.value = ""

    # -- Envío por transferencia bancaria: listado de movimientos ya registrados ---------------------

    _render_bank_page = _montar_paginacion(
        bank_state,
        bank_list_view,
        bank_page_view,
        bank_pagination,
        _HEADERS_BANK_LIST,
        _bank_list_row,
        "Sin movimientos bancarios registrados.",
    )

    def _reload_bank_list() -> None:
        """Recarga del listado: reaplica el filtro guardado y vuelve a la primera página (CB-04)."""
        with _session() as session:
            bank_state["rows"] = BankSyncService(session, settings).list_transactions(
                bank_state["filter"], "date", True
            )
        bank_state["page"] = 0
        _render_bank_page()

    def _on_bank_filter(_button: widgets.Button | None = None) -> None:
        """Aplica el filtro al listado. Un fallo avisa saneado y conserva lo cargado (CB-03)."""
        try:
            flt = BankTransactionFilter(
                text=bank_text.value,
                direction=bank_direction.value,
                date_from=_optional_date(bank_date_from.value, "Desde", _FILTRO_CODE),
                date_to=_optional_date(bank_date_to.value, "Hasta", _FILTRO_CODE),
            )
            with _session() as session:
                rows = BankSyncService(session, settings).list_transactions(flt, "date", True)
        except Exception as exc:
            bank_error.value = render_error(exc, "listar los movimientos bancarios")
            return
        bank_error.value = ""
        bank_state["filter"] = flt
        bank_state["rows"] = rows
        bank_state["page"] = 0
        _render_bank_page()

    def _on_bank_clear(_button: widgets.Button) -> None:
        """Vacía el formulario y vuelve al listado completo."""
        bank_text.value = ""
        bank_date_from.value = ""
        bank_date_to.value = ""
        bank_direction.value = None
        _on_bank_filter()

    # -- Envío desde wallet: listado de transferencias on-chain ya registradas -----------------------

    _render_wallet_page = _montar_paginacion(
        wallet_state,
        wallet_list_view,
        wallet_page_view,
        wallet_pagination,
        _HEADERS_WALLET_LIST,
        _wallet_list_row,
        "Sin transferencias registradas para esta cartera.",
    )

    def _wallet_option(row: dict[str, Any]) -> str:
        """Opción del selector de cartera: alias o dirección abreviada."""
        alias = (row["alias"] or "").strip()
        return alias or _abbrev(row["display_address"])

    def _refresh_wallet_options() -> None:
        """Carteras propias del registro. Cambiar opciones es recarga propia: no re-dispara."""
        with _session() as session:
            wallets = WalletService(session, settings).own_wallets()
        options = [(_wallet_option(row), row["id"]) for row in wallets] or [("sin carteras", None)]
        previous = wallet_dd.value
        wallet_state["bulk"] = True
        try:
            wallet_dd.options = options
            values = [value for _, value in options]
            wallet_dd.value = previous if previous in values else values[0]
        finally:
            wallet_state["bulk"] = False

    def _reload_wallet_list() -> None:
        """Recarga del listado: reaplica el filtro guardado y vuelve a la primera página (CB-04)."""
        if wallet_dd.value is None:
            wallet_state["rows"] = []
            wallet_state["page"] = 0
            _render_wallet_page()
            return
        with _session() as session:
            wallet_state["rows"] = WalletService(session, settings).wallet_transactions(
                wallet_dd.value, wallet_state["filter"], "time", True
            )
        wallet_state["page"] = 0
        _render_wallet_page()

    def _on_wallet_filter(_button: widgets.Button | None = None) -> None:
        """Aplica el filtro al listado on-chain. Un fallo avisa saneado y conserva lo cargado."""
        try:
            flt = WalletTransactionFilter(
                counterparty=wallet_counterparty.value,
                asset=wallet_asset.value,
                date_from=_optional_date(wallet_date_from.value, "Desde", _FILTRO_CODE),
                date_to=_optional_date(wallet_date_to.value, "Hasta", _FILTRO_CODE),
            )
            if wallet_dd.value is None:
                wallet_state["filter"] = flt
                wallet_state["rows"] = []
                wallet_state["page"] = 0
                _render_wallet_page()
                return
            with _session() as session:
                rows = WalletService(session, settings).wallet_transactions(
                    wallet_dd.value, flt, "time", True
                )
        except Exception as exc:
            wallet_error.value = render_error(exc, "listar las transferencias de la cartera")
            return
        wallet_error.value = ""
        wallet_state["filter"] = flt
        wallet_state["rows"] = rows
        wallet_state["page"] = 0
        _render_wallet_page()

    def _on_wallet_clear(_button: widgets.Button) -> None:
        """Vacía el formulario y vuelve al listado completo de la cartera elegida."""
        wallet_counterparty.value = ""
        wallet_asset.value = ""
        wallet_date_from.value = ""
        wallet_date_to.value = ""
        _on_wallet_filter()

    def _on_wallet_pick(_change: dict[str, Any]) -> None:
        """Elegir otra cartera carga su listado con el filtro vigente; no toca otras secciones."""
        if wallet_state["bulk"]:
            return
        try:
            _reload_wallet_list()
        except Exception as exc:
            wallet_error.value = render_error(exc, "cargar las transferencias de la cartera")

    # -- Calculadora: callbacks -------------------------------------------------------------------

    def _leg_for(dropdown: widgets.Dropdown) -> dict[str, Any]:
        leg = state["legs"].get(dropdown.value)
        if leg is None:
            raise DomainError(
                f"Pata «{dropdown.description}» no reconocida: recargue las patas",
                code=_CALC_CODE,
            )
        return leg

    def _on_calc(_button: widgets.Button) -> None:
        try:
            amount = _parse_amount(amount_text.value, _CALC_CODE)
            pct = _parse_commission_pct(commission_text.value)
            from_leg = _leg_for(from_dd)
            to_leg = _leg_for(to_dd)
            with _session() as session:
                result = quote_change(
                    amount,
                    from_leg["symbol"],
                    to_leg["symbol"],
                    pct,
                    settings=settings,
                    session=session,
                )
        except Exception as exc:
            calc_view.value = render_error(exc, "calcular el cambio")
            return
        calc_view.value = render_quote(from_dd.value, to_dd.value, result)

    # -- Sincronización: callbacks ---------------------------------------------------------------------

    def _wallet_targets() -> list[tuple[int, int]]:
        """Pares (wallet_id, chain_id) de las carteras implicadas en las dos patas, sin repetir."""
        targets: list[tuple[int, int]] = []
        for dropdown in (from_dd, to_dd):
            leg = state["legs"].get(dropdown.value)
            if leg is None or leg["wallet_id"] is None or leg["chain_id"] is None:
                continue
            pair = (leg["wallet_id"], leg["chain_id"])
            if pair not in targets:
                targets.append(pair)
        return targets

    def _leg_network(wallet_id: int, chain_id: int) -> str:
        for leg in state["legs"].values():
            if leg["wallet_id"] == wallet_id and leg["chain_id"] == chain_id:
                return str(leg["network"] or chain_id)
        return str(chain_id)

    def _sync_bank() -> str:
        with _session() as session:
            BankSyncService(session, settings).sync_now()
        return status_banner("Banco sincronizado.", "ok")

    def _sync_wallets() -> list[str]:
        targets = _wallet_targets()
        if not targets:
            return [
                status_banner(
                    "Ninguna de las patas seleccionadas es una cartera: no hay wallet que sincronizar.",
                    "warning",
                )
            ]
        messages: list[str] = []
        for wallet_id, chain_id in targets:
            network = _leg_network(wallet_id, chain_id)
            try:
                with _session() as session:
                    results = WalletService(session, settings).sync_wallet(wallet_id, chain_id)
            except Exception as exc:
                messages.append(render_error(exc, f"sincronizar la cartera de la red {network}"))
                continue
            failed = _red_fallida(results)
            if failed is not None:
                # Una red fallida informa su error saneado en lugar del banner de éxito; las
                # demás redes siguen sincronizándose.
                messages.append(
                    status_banner(
                        f"Fallo al sincronizar la cartera de la red {network}: "
                        f"{_resumen_fallo(failed)}",
                        "error",
                    )
                )
                continue
            messages.append(status_banner(f"Cartera de {network} sincronizada.", "ok"))
        return messages

    def _on_bank(_button: widgets.Button) -> None:
        refresh_view.value = ""
        try:
            refresh_view.value = _sync_bank()
        except Exception as exc:
            # El aviso muestra el error del servicio y la pantalla mantiene lo cargado.
            refresh_view.value = render_error(exc, "sincronizar el banco")
            return
        _reload_loaded_views()

    def _on_wallet(_button: widgets.Button) -> None:
        refresh_view.value = "".join(_sync_wallets())
        _reload_loaded_views()

    def _on_all(_button: widgets.Button) -> None:
        """Sincronizar todo: banco y wallets de las dos patas, y nada más."""
        messages: list[str] = []
        try:
            messages.append(_sync_bank())
        except Exception as exc:
            messages.append(render_error(exc, "sincronizar el banco"))
        messages.extend(_sync_wallets())
        refresh_view.value = "".join(messages)
        _reload_loaded_views()

    # -- Alta manual en efectivo: callback ---------------------------------------------------------

    def _on_cash_add(_button: widgets.Button) -> None:
        side = cash_direction.value
        try:
            fields = {
                "occurred_at": _midnight_utc(_parse_date(cash_date.value, "Fecha", _CASH_CODE)),
                "amount_eur": _parse_amount(cash_amount.value, _CASH_CODE),
                "direction": side,
                "description": _optional(cash_description.value),
            }
            with _session() as session:
                CashService(session).add_movement(CashMovementCreate(**fields))
        except Exception as exc:
            cash_view.value = render_error(exc, "dar de alta el movimiento en efectivo")
            return
        cash_view.value = status_banner(
            f"Movimiento de efectivo registrado como {_SENTIDO[side]}.", "ok"
        )
        cash_amount.value = ""
        # El movimiento nuevo aparece entre los seleccionables del lado correspondiente.
        _seccion(candidates_error, "cargar los candidatos", _refresh_candidates)

    # -- Emparejamiento: callbacks ------------------------------------------------------------------

    def _leg_input(dropdown: widgets.Dropdown, side: str) -> LinkLegInput:
        full_id = state["candidates"][side].get(dropdown.value)
        if full_id is None:
            raise DomainError(
                f"Seleccione un candidato de {_SIDE_LABEL[side]}: no hay ninguno disponible",
                code=_LINK_CODE,
            )
        with _session() as session:
            service = TransferLinkService(session, settings)
            resolution = service.resolve_candidate_id(side, full_id)["resolution"]
            if resolution is None:
                raise DomainError(
                    f"{_SIDE_LABEL[side]}: el movimiento elegido ya no está disponible",
                    code=_LINK_CODE,
                )
            kind, source_id = resolution
            return LinkLegInput(source_kind=kind, source_id=source_id)

    def _on_create_link(_button: widgets.Button) -> None:
        try:
            incoming = _leg_input(in_dd, "incoming")
            outgoing = _leg_input(out_dd, "outgoing")
            data = TransferLinkCreate(
                incoming=incoming, outgoing=outgoing, notes=_optional(link_notes.value)
            )
            with _session() as session:
                link = TransferLinkService(session, settings).create_link(data)
        except Exception as exc:
            link_view.value = render_error(exc, "crear el enlace")
            return
        link_view.value = status_banner(
            f"Enlace {_esc(link['id'])} registrado.", "ok"
        ) + render_link_legs(link)
        link_notes.value = ""
        _reload_loaded_views()

    # -- Sincronización al pie de sección ------------------------------------------------------------

    def _on_sync_bank_list(_button: widgets.Button) -> None:
        """Sincroniza AIS como «Sincronizar» del explorador bancario y recarga su listado."""
        try:
            with _session() as session:
                result = BankSyncService(session, settings).sync_now()
        except Exception as exc:
            bank_error.value = render_error(exc, "sincronizar por AIS")
            return
        _seccion(bank_error, "recargar los movimientos bancarios", _reload_bank_list)
        if not bank_error.value:
            detalle = result.get("sync") if isinstance(result, dict) else None
            mensaje = (
                f"Sincronización AIS: {format_sync_counters(detalle)}"
                if detalle is not None
                else "Banco sincronizado."
            )
            bank_error.value = status_banner(mensaje, "ok")

    def _on_sync_wallet_list(_button: widgets.Button) -> None:
        """Sincroniza la cartera elegida en todas sus redes y recarga su listado.

        Con una red fallida el aviso muestra su `error_summary` saneado y no se recarga el
        listado ni se muestra el banner de éxito. Una lista vacía (cartera sin redes) es un
        aviso, no un fallo.
        """
        if wallet_dd.value is None:
            _seccion(wallet_error, "recargar las transferencias de la cartera", _reload_wallet_list)
            return
        try:
            with _session() as session:
                results = WalletService(session, settings).sync_wallet(wallet_dd.value)
        except Exception as exc:
            wallet_error.value = render_error(exc, "sincronizar la cartera")
            return
        failed = _red_fallida(results)
        if failed is not None:
            network = str(failed.get("network") or failed.get("chain_id") or "sin nombre")
            wallet_error.value = status_banner(
                f"Fallo al sincronizar la cartera en la red {network}: {_resumen_fallo(failed)}",
                "error",
            )
            return
        _seccion(wallet_error, "recargar las transferencias de la cartera", _reload_wallet_list)
        if not wallet_error.value:
            if results:
                wallet_error.value = status_banner("Cartera sincronizada.", "ok")
            else:
                wallet_error.value = status_banner(
                    "La cartera no tiene redes para sincronizar.", "warning"
                )

    btn_calc.on_click(_on_calc)
    btn_bank.on_click(_on_bank)
    btn_wallet.on_click(_on_wallet)
    btn_all.on_click(_on_all)
    btn_cash.on_click(_on_cash_add)
    btn_link.on_click(_on_create_link)
    btn_bank_filter.on_click(_on_bank_filter)
    btn_bank_clear.on_click(_on_bank_clear)
    btn_wallet_filter.on_click(_on_wallet_filter)
    btn_wallet_clear.on_click(_on_wallet_clear)
    btn_refresh_bank.on_click(_on_sync_bank_list)
    btn_refresh_wallet.on_click(_on_sync_wallet_list)
    for dropdown in (from_dd, to_dd, in_dd, out_dd):
        dropdown.observe(_on_pick, names="value")
    wallet_dd.observe(_on_wallet_pick, names="value")

    _reload_loaded_views()

    calculator_box = widgets.VBox(
        [
            amount_text,
            from_dd,
            to_dd,
            commission_text,
            widgets.HBox([btn_calc]),
            legs_error,
            calc_view,
            calc_notice,
        ]
    )
    calculator_box.add_class("cm-card")
    refresh_box = widgets.VBox([widgets.HBox([btn_bank, btn_wallet, btn_all]), refresh_view])
    refresh_box.add_class("cm-card")
    cash_box = widgets.VBox(
        [
            widgets.HBox([cash_date, cash_direction]),
            widgets.HBox([cash_amount, cash_description, btn_cash]),
            cash_view,
        ]
    )
    cash_box.add_class("cm-card")
    link_box = widgets.VBox(
        [
            candidates_error,
            in_dd,
            out_dd,
            widgets.HBox([link_notes, btn_link]),
            link_view,
        ]
    )
    link_box.add_class("cm-card")
    bank_box = widgets.VBox(
        [
            bank_howto,
            bank_filters,
            bank_error,
            bank_list_view,
            bank_pagination,
            bank_page_view,
            btn_refresh_bank,
        ]
    )
    bank_box.add_class("cm-card")
    wallet_box = widgets.VBox(
        [
            wallet_howto,
            wallet_filters,
            wallet_error,
            wallet_list_view,
            wallet_pagination,
            wallet_page_view,
            btn_refresh_wallet,
        ]
    )
    wallet_box.add_class("cm-card")
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Centro de transferencias", "calculadora orientativa · sincronización · enlaces"
                )
            ),
            widgets.HTML(value="<h4>Calculadora</h4>"),
            calculator_box,
            widgets.HTML(value="<h4>Sincronización</h4>"),
            refresh_box,
            widgets.HTML(value="<h4>Emparejamiento</h4>"),
            link_box,
            widgets.HTML(value="<h4>Alta manual de un movimiento en efectivo</h4>"),
            cash_box,
            widgets.HTML(value="<h4>Envío por transferencia bancaria</h4>"),
            bank_box,
            widgets.HTML(value="<h4>Envío desde wallet</h4>"),
            wallet_box,
        ],
        layout={"padding": "8px"},
    )


def show_transfers_hub(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve la pantalla; Jupyter la muestra como resultado de la celda."""
    return build_transfers_hub(settings)
