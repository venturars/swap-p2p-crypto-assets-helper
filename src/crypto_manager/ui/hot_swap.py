"""Intercambio en caliente: calculadora orientativa, refrescos, efectivo y emparejamiento 1:1.

Raíz de composición del cuaderno `hot_swap.ipynb`. Presenta lo devuelto por los servicios:
`AccountOverviewService` y `WalletService` para las patas, `quote_change` para el cálculo,
`BankSyncService`/`WalletService` para los refrescos, `CashService` para el alta manual y
`TransferLinkService` para los candidatos y el enlace. No importa `models`, `banking`,
`blockchain` ni `web3`. La calculadora es orientativa: sus cifras no se guardan ni se copian
al enlace, que conserva la valoración real de cada movimiento. Los errores salen saneados por
`error_message`. Importes, tipos y precios son `Decimal` de extremo a extremo.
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
from crypto_manager.operations.schemas import CashMovementCreate, LinkLegInput, TransferLinkCreate
from crypto_manager.operations.service import BankSyncService, CashService, WalletService
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.ui.errors import error_message
from crypto_manager.ui.theme import (
    button_style,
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
# Campos de la calculadora y de los formularios: ancho común para que las filas alineen.
_FIELD_LAYOUT = widgets.Layout(width="420px")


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


def _eur_label(value: Decimal | None) -> str:
    """Valor EUR de un candidato: dos decimales con sufijo, o «sin tipo» si no hay tipo local."""
    if value is None:
        return "sin tipo"
    return f"{Decimal(value):.2f}".replace(".", ",") + " EUR"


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


def render_error(exc: Exception, action: str = "completar la operación") -> str:
    """Error saneado en un banner; sin importes ni datos de contraparte."""
    return status_banner(f"Error al {action}: {error_message(exc)}", "error")


def _pct_text(pct: Decimal) -> str:
    """Comisión aplicada como porcentaje legible, p. ej. «2,5 %»."""
    return f"{_pct_plain(Decimal(pct) * 100)} %".replace(".", ",")


def _pct_plain(pct: Decimal) -> str:
    """Porcentaje sin ceros sobrantes en formato plano; nunca pasa por ``float``."""
    text = format(Decimal(pct).normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def render_quote(from_label: str, to_label: str, result: dict[str, Decimal]) -> str:
    """Resultado de la calculadora: bruto, comisión, envío y tipo, con el aviso visible."""
    rows = [
        _row(["Ingreso", _esc(from_label)]),
        _row(["Envío", _esc(to_label)]),
        _row(["Bruto", _num(result["gross_asset"])]),
        _row(
            [
                "Comisión",
                f"{_num(result['commission_asset'])} ({_pct_text(result['commission_pct'])})",
            ]
        ),
        _row(["Envío neto", _num(result["net_asset"])]),
        _row(["Tipo", _num(result["rate"])]),
    ]
    banner = status_banner(_AVISO_ORIENTATIVO, "warning")
    return f'<div class="cm-card">{table_html(_HEADERS_QUOTE, rows)}{banner}</div>'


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


def build_hot_swap(settings: Settings | None = None) -> widgets.VBox:
    """Construye la pantalla del intercambio en caliente con sus cuatro secciones.

    Cada acción abre su propia `Session` corta y delega en los servicios. El cálculo de la
    calculadora usa clientes frescos sin `Session`: no escribe en la base de datos. Un error se
    muestra saneado y no deja cifras parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _session() -> Iterator[Session]:
        with Session(engine) as session:
            yield session
            session.commit()

    state: dict[str, Any] = {"legs": {}, "candidates": {"incoming": {}, "outgoing": {}}}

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

    # -- Refrescos -----------------------------------------------------------------------------
    btn_bank = widgets.Button(
        description="Refrescar banco", icon="bank", style=button_style("primary")
    )
    btn_wallet = widgets.Button(
        description="Refrescar wallet", icon="refresh", style=button_style("neutral")
    )
    btn_all = widgets.Button(
        description="Refrescar todo", icon="magic", style=button_style("neutral")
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
                    # CB-08: token sin mapeo de símbolo en el catálogo queda fuera de la calculadora.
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
        for dropdown in (from_dd, to_dd):
            dropdown.options = options
            if dropdown.value not in legs:
                dropdown.value = _BANK_LEG
        # Las dos patas no pueden quedar en la misma opción; el destino apunta a la primera cartera.
        if to_dd.value == from_dd.value:
            wallet_leg = next((key for key in options if key not in (_BANK_LEG, _CASH_LEG)), None)
            to_dd.value = wallet_leg or (_CASH_LEG if from_dd.value == _BANK_LEG else _BANK_LEG)

    def _candidate_option(row: dict[str, Any]) -> str:
        """Opción del desplegable: id exacto, cuenta y valor EUR separados por el separador común."""
        return _OPTION_SEP.join([row["id"], _esc(row["cuenta"]), _eur_label(row["valor_eur"])])

    def _refresh_candidates() -> None:
        """Opciones de candidatos por lado (RF-09): los más recientes, sin resolver."""
        with _session() as session:
            service = TransferLinkService(session, settings)
            rows = {side: service.list_candidate_details(side) for side in ("incoming", "outgoing")}
        for side in ("incoming", "outgoing"):
            state["candidates"][side] = {_candidate_option(row): row["id"] for row in rows[side]}
        for dropdown, side in ((in_dd, "incoming"), (out_dd, "outgoing")):
            options = list(state["candidates"][side]) or [_EMPTY_CANDIDATE]
            previous = dropdown.value
            dropdown.options = options
            dropdown.value = previous if previous in options else options[0]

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
            result = quote_change(
                amount, from_leg["symbol"], to_leg["symbol"], pct, settings=settings
            )
        except Exception as exc:
            calc_view.value = render_error(exc, "calcular el cambio")
            return
        calc_view.value = render_quote(from_dd.value, to_dd.value, result)

    # -- Refrescos: callbacks ---------------------------------------------------------------------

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
                    "Ninguna de las patas seleccionadas es una cartera: no hay wallet que refrescar.",
                    "warning",
                )
            ]
        messages: list[str] = []
        for wallet_id, chain_id in targets:
            network = _leg_network(wallet_id, chain_id)
            try:
                with _session() as session:
                    WalletService(session, settings).sync_wallet(wallet_id, chain_id)
            except Exception as exc:
                messages.append(render_error(exc, f"sincronizar la cartera de la red {network}"))
                continue
            messages.append(status_banner(f"Cartera de {network} sincronizada.", "ok"))
        return messages

    def _on_bank(_button: widgets.Button) -> None:
        refresh_view.value = ""
        try:
            refresh_view.value = _sync_bank()
        except Exception as exc:
            # CB-05: el aviso muestra el error del servicio y la pantalla mantiene lo cargado.
            refresh_view.value = render_error(exc, "sincronizar el banco")
            return
        _reload_loaded_views()

    def _on_wallet(_button: widgets.Button) -> None:
        refresh_view.value = "".join(_sync_wallets())
        _reload_loaded_views()

    def _on_all(_button: widgets.Button) -> None:
        """Refrescar todo: banco y wallets de las dos patas, y nada más (RF-08)."""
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
        # RF-08: el movimiento nuevo aparece entre los seleccionables del lado correspondiente.
        _seccion(candidates_error, "refrescar los candidatos", _refresh_candidates)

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

    btn_calc.on_click(_on_calc)
    btn_bank.on_click(_on_bank)
    btn_wallet.on_click(_on_wallet)
    btn_all.on_click(_on_all)
    btn_cash.on_click(_on_cash_add)
    btn_link.on_click(_on_create_link)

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
        [candidates_error, in_dd, out_dd, widgets.HBox([link_notes, btn_link]), link_view]
    )
    link_box.add_class("cm-card")
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Intercambio en caliente", "calculadora orientativa · refrescos · enlaces"
                )
            ),
            widgets.HTML(value="<h4>Calculadora</h4>"),
            calculator_box,
            widgets.HTML(value="<h4>Refrescos</h4>"),
            refresh_box,
            widgets.HTML(value="<h4>Alta manual de un movimiento en efectivo</h4>"),
            cash_box,
            widgets.HTML(value="<h4>Emparejamiento</h4>"),
            link_box,
        ],
        layout={"padding": "8px"},
    )


def show_hot_swap(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve la pantalla; Jupyter la muestra como resultado de la celda."""
    return build_hot_swap(settings)
