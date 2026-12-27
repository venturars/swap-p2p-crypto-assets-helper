"""Explorador de carteras propias: saldos, valores USD, transacciones, detalle y actividad.

Solo presenta los diccionarios que devuelve ``WalletService`` y ``WalletRegistryService``. No
importa modelos ni Web3. Solo el botón «Sincronizar cartera» consulta el RPC, a través de
``WalletService.sync_wallet``; el resto del explorador lee la base local.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import ipywidgets as widgets
from sqlalchemy.orm import Session

from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import WalletTransactionFilter
from crypto_manager.operations.service import WalletService
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui.clipboard import copy_text
from crypto_manager.ui.theme import (
    button_style,
    empty_state,
    header,
    mono,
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
}
_KIND_LABELS = {"externa": "externa", "interna": "interna entre carteras propias"}
_SORT_OPTIONS = [("Tiempo", "time"), ("Moneda", "asset"), ("Red", "network"), ("Valor USD", "usd")]
_PERIOD_OPTIONS = [("Día", "day"), ("Semana", "week"), ("Mes", "month"), ("Año", "year")]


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


def _num(value: Decimal | int) -> str:
    """Muestra un importe tal cual está en la base, sin redondear ni estimar."""
    return format(Decimal(value), "f")


def _usd(value: Decimal | None) -> str:
    """Valor USD con su unidad, o «sin valor» si la moneda no tiene tasa."""
    return "sin valor" if value is None else f"{_num(value)} USD"


def _when(value: datetime | None) -> str:
    """Fecha ya convertida a la zona de visualización por el servicio."""
    return "—" if value is None else value.strftime("%Y-%m-%d %H:%M")


def _block(number: int | None) -> str:
    return "—" if number is None else str(number)


def _row(cells: list[Any]) -> str:
    """Fila HTML con cada celda escapada."""
    return "".join(f"<td>{_esc(cell)}</td>" for cell in cells)


def _error_text(exc_or_text: Any) -> str:
    """Texto de error saneado: sin credenciales y con direcciones abreviadas."""
    return _abbreviate_addresses(redact_text(str(exc_or_text)))


def render_wallet_summary(summary: dict[str, Any]) -> str:
    """Cabecera, saldos por red y moneda, valor USD, actividad y sincronización de una cartera.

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
        parts.append(
            f"<p>Transacciones confirmadas: {_esc(summary['transaction_count'])} · "
            f"Valor total en USD: {_esc(_usd(summary['usd_total']))}</p>"
        )
        balance_rows = [
            _row(
                [
                    net["network"],
                    a["asset"],
                    _num(a["entradas"]),
                    _num(a["salidas"]),
                    _num(a["saldo"]),
                    _usd(a["usd_value"]),
                ]
            )
            for net in summary["by_network"]
            for a in net["assets"]
        ]
        parts.append(
            section_card(
                "Saldos por red y moneda",
                table_html(
                    ["Red", "Moneda", "Entradas", "Salidas", "Saldo", "Valor USD"],
                    balance_rows,
                )
                if balance_rows
                else "<p>Sin saldos por red.</p>",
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


def render_transactions(rows: list[dict[str, Any]]) -> str:
    """Lista de transacciones con direcciones y hash abreviados; el detalle va aparte."""
    if not rows:
        return empty_state("No hay transacciones que cumplan los criterios.")
    body = []
    for row in rows:
        counterparty = row["to_address"] if row["direction"] == "enviada" else row["from_address"]
        body.append(
            _row(
                [
                    _when(row["occurred_at"]),
                    row["network"],
                    row["asset"],
                    row["direction"],
                    _KIND_LABELS.get(row["kind"], row["kind"]),
                    _num(row["amount"]),
                    _usd(row["usd_value"]),
                    _abbrev(counterparty),
                    _abbrev(row["tx_hash"]),
                ]
            )
        )
    headers = [
        "Fecha",
        "Red",
        "Moneda",
        "Sentido",
        "Tipo",
        "Importe",
        "Valor USD",
        "Contraparte",
        "Hash",
    ]
    return table_html(headers, body)


def render_transaction_detail(row: dict[str, Any]) -> str:
    """Detalle de una transacción con direcciones y hash completos."""
    fields = [
        ("Hash", row["tx_hash"], True),
        ("Fecha y hora", _when(row["occurred_at"]), False),
        ("Red", row["network"], False),
        ("Moneda", row["asset"], False),
        ("Importe", _num(row["amount"]), False),
        ("Origen", row["from_address"] or "—", True),
        ("Destino", row["to_address"] or "—", True),
        ("Sentido desde la cartera", row["direction"], False),
        ("Tipo", _KIND_LABELS.get(row["kind"], row["kind"]), False),
        ("Valor en USD", _usd(row["usd_value"]), False),
    ]
    body = [
        f"<td>{_esc(label)}</td><td>{mono(value) if full else _esc(value)}</td>"
        for label, value, full in fields
    ]
    return section_card("Detalle de la transacción", table_html(["Campo", "Valor"], body))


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


def render_error(exc: Exception, action: str = "cargar la cartera") -> str:
    """Muestra el error saneado: sin credenciales y con las direcciones abreviadas.

    ``action`` nombra lo que fallaba, por ejemplo «sincronizar la cartera».
    """
    return f"<p><strong>Error al {_esc(action)}:</strong> {_esc(_error_text(exc))}</p>"


def _wallet_label(wallet: dict[str, Any]) -> str:
    name = wallet["alias"] or "Sin alias"
    networks = ", ".join(wallet["networks"]) or "sin redes"
    return f"{name} · {networks} · {_abbrev(wallet['display_address'])}"


def _tx_label(row: dict[str, Any]) -> str:
    return (
        f"{_when(row['occurred_at'])} · {row['network']} · {row['asset']} · "
        f"{row['direction']} · {_num(row['amount'])}"
    )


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
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO") from exc
    if not amount.is_finite():
        raise DomainError("Importe no válido", code="FILTRO_NO_VALIDO")
    return amount


def build_wallet_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el explorador de la cartera elegida con sus controles.

    Cada cambio de cartera, sincronización o filtro vuelve a pedir datos al servicio. Un error
    se muestra saneado y no deja cifras parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    @contextmanager
    def _service() -> Iterator[WalletService]:
        with Session(engine) as session:
            yield WalletService(session, settings)

    with _service() as service:
        wallets = service.own_wallets()

    if not wallets:
        return widgets.VBox(
            [
                style_tag(),
                widgets.HTML(
                    value="<h3>Explorador de carteras</h3>"
                    "<p>No hay carteras propias guardadas. Regístralas desde la pestaña "
                    "Wallets del tablero.</p>"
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
    sync_button = widgets.Button(
        description="Sincronizar cartera", icon="refresh", style=button_style("primary")
    )
    sync_view = widgets.HTML(value="")
    copy_button = widgets.Button(
        description="Copiar dirección", icon="copy", style=button_style("neutral")
    )
    copy_view = widgets.HTML(value="")
    summary_view = widgets.HTML(value="")

    period = widgets.Dropdown(options=_PERIOD_OPTIONS, value="month", description="Periodo")
    volume_view = widgets.HTML(value="")

    asset_filter = widgets.Dropdown(options=[("Todas las monedas", None)], description="Moneda")
    network_filter = widgets.Dropdown(options=[("Todas las redes", None)], description="Red")
    direction_filter = widgets.Dropdown(
        options=[("Todas", None), ("Recibidas", "recibida"), ("Enviadas", "enviada")],
        description="Sentido",
    )
    address_text = widgets.Text(description="Dirección", placeholder="Completa o parcial")
    hash_text = widgets.Text(description="Hash", placeholder="Hash de transacción")
    amount_text = widgets.Text(description="Importe", placeholder="Importe exacto")
    date_from_text = widgets.Text(description="Desde", placeholder="AAAA-MM-DD")
    date_to_text = widgets.Text(description="Hasta", placeholder="AAAA-MM-DD")
    sort_by = widgets.Dropdown(options=_SORT_OPTIONS, value="time", description="Ordenar")
    sort_desc = widgets.Dropdown(
        options=[("Descendente", True), ("Ascendente", False)], value=True, description="Orden"
    )
    apply_button = widgets.Button(
        description="Aplicar filtros", icon="filter", style=button_style("primary")
    )
    clear_button = widgets.Button(description="Limpiar", style=button_style("neutral"))
    filter_view = widgets.HTML(value="")
    list_view = widgets.HTML(value="")
    tx_select = widgets.Dropdown(options=[], description="Transacción")
    detail_view = widgets.HTML(value="")

    state: dict[str, list[dict[str, Any]]] = {"rows": []}

    def _show_detail(tx_id: int | None) -> None:
        row = next((r for r in state["rows"] if r["id"] == tx_id), None)
        detail_view.value = (
            render_transaction_detail(row) if row is not None else empty_state("Sin transacción.")
        )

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
        list_view.value = render_transactions(rows)
        tx_select.options = [(_tx_label(r), r["id"]) for r in rows]
        _show_detail(tx_select.value)

    def _render_volume() -> None:
        try:
            with _service() as service:
                rows = service.wallet_volume(selector.value, period.value)
            volume_view.value = render_volume(rows)
        except Exception as exc:
            volume_view.value = render_error(exc, "calcular el volumen")

    def _load_wallet(wallet_id: int) -> None:
        """Carga el resumen de la cartera y, con él, sus opciones, lista y volumen."""
        try:
            with _service() as service:
                summary = service.wallet_summary(wallet_id)
        except Exception as exc:
            summary_view.value = render_error(exc)
            list_view.value = ""
            volume_view.value = ""
            detail_view.value = ""
            state["rows"] = []
            tx_select.options = []
            return
        summary_view.value = render_wallet_summary(summary)
        net_options = [(n["network"], n["chain_id"]) for n in summary["last_syncs"]]
        network.options = [("Todas las redes", None), *net_options]
        network_filter.options = [("Todas las redes", None), *net_options]
        assets = sorted({a["asset"] for n in summary["by_network"] for a in n["assets"]})
        asset_filter.options = [("Todas las monedas", None), *((a, a) for a in assets)]
        _apply_filters()
        _render_volume()

    def _on_wallet(change: dict[str, Any]) -> None:
        if change["name"] == "value" and change["new"] is not None:
            sync_view.value = ""
            copy_view.value = ""
            _load_wallet(change["new"])

    def _on_sync(_button: widgets.Button) -> None:
        """Sincroniza la red elegida o todas, y refresca toda la vista al terminar."""
        wallet_id = selector.value
        sync_button.disabled = True
        try:
            with _service() as service:
                if network.value is None:
                    result = service.sync_wallet(wallet_id)
                else:
                    result = service.sync_wallet(wallet_id, chain_id=network.value)
            sync_view.value = render_sync_result(result)
        except Exception as exc:
            sync_view.value = render_error(exc, "sincronizar la cartera")
        finally:
            sync_button.disabled = False
        _load_wallet(wallet_id)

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

    def _on_tx(change: dict[str, Any]) -> None:
        if change["name"] == "value":
            _show_detail(change["new"])

    def _on_period(change: dict[str, Any]) -> None:
        if change["name"] == "value" and change["new"] is not None:
            _render_volume()

    selector.observe(_on_wallet, names="value")
    period.observe(_on_period, names="value")
    sort_by.observe(lambda _c: _apply_filters(), names="value")
    sort_desc.observe(lambda _c: _apply_filters(), names="value")
    tx_select.observe(_on_tx, names="value")
    sync_button.on_click(_on_sync)
    copy_button.on_click(_on_copy)
    apply_button.on_click(lambda _b: _apply_filters())
    clear_button.on_click(_on_clear)

    _load_wallet(selector.value)
    return widgets.VBox(
        [
            style_tag(),
            widgets.HTML(
                value=header(
                    "Explorador de carteras",
                    "Saldos, valores USD, transacciones y actividad de una cartera propia. "
                    "Solo la sincronización consulta la red; el resto lee la base local.",
                )
            ),
            widgets.HBox([selector, network, sync_button, copy_button]),
            sync_view,
            copy_view,
            summary_view,
            widgets.HTML(value="<h4>Volumen</h4>"),
            period,
            volume_view,
            widgets.HTML(value="<h4>Transacciones</h4>"),
            widgets.HBox([asset_filter, network_filter, direction_filter]),
            widgets.HBox([address_text, hash_text, amount_text]),
            widgets.HBox([date_from_text, date_to_text, sort_by, sort_desc]),
            widgets.HBox([apply_button, clear_button]),
            filter_view,
            list_view,
            tx_select,
            detail_view,
        ],
        layout={"padding": "8px"},
    )


def show_wallet_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_wallet_explorer(settings)
