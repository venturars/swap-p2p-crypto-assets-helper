"""Explorador de carteras propias: selector y vista de un informe por cartera.

Solo presenta los diccionarios que devuelve ``WalletService``. No importa modelos ni Web3.
Solo el botón «Sincronizar cartera» consulta el RPC, a través de ``WalletService.sync_wallet``;
el resto del explorador lee la base local.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
from IPython.display import clear_output, display
from sqlalchemy.orm import Session

from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.database.session import ensure_schema
from crypto_manager.operations.service import WalletService

_ADDRESS_PATTERN = re.compile(r"0x[0-9a-fA-F]{40}")


def _esc(value: Any) -> str:
    """Escapa cualquier valor procedente de la base antes de pintarlo en HTML."""
    return html.escape("" if value is None else str(value))


def _abbrev(address: str | None) -> str:
    """Abrevia una dirección para avisos y selectores: primeros 6 y últimos 4 caracteres."""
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


def _when(value: datetime | None) -> str:
    """Fecha de actividad ya convertida a la zona de visualización por el servicio."""
    return "—" if value is None else value.strftime("%Y-%m-%d %H:%M")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    """Tabla HTML con todas las celdas escapadas."""
    head = "".join(f"<th>{_esc(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{_esc(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _section(title: str, content: str) -> str:
    return f"<h4>{_esc(title)}</h4>{content}"


def render_wallet_report(report: dict[str, Any]) -> str:
    """Convierte el informe de ``WalletService.wallet_report`` en HTML escapado.

    Sin movimientos muestra un aviso y no lista saldos ni estadísticas con cifras.
    """
    wallet = report["wallet"]
    title = wallet["alias"] or "Cartera sin alias"
    header = (
        f"<h3>{_esc(title)}</h3>"
        f"<p>Redes: {_esc(', '.join(wallet['networks']) or '—')} · "
        f"Dirección: {_esc(wallet['display_address'])}</p>"
    )
    sync_line = "".join(_sync_line(sync) for sync in report["last_syncs"])

    if not report["has_movements"]:
        warning = (
            f"<p><strong>Aviso:</strong> la cartera {_esc(_abbrev(wallet['display_address']))} "
            "no tiene movimientos confirmados sincronizados.</p>"
        )
        return header + warning + sync_line

    activity = report["activity"]
    parts = [
        header,
        _section(
            "Saldos por activo",
            _table(
                ["Activo", "Entradas", "Salidas", "Saldo", "Movimientos"],
                [
                    [
                        b["asset"],
                        _num(b["entradas"]),
                        _num(b["salidas"]),
                        _num(b["saldo"]),
                        b["movimientos"],
                    ]
                    for b in report["balances"]
                ],
            ),
        ),
        _section(
            "Actividad",
            f"<p>Primera: {_when(activity['first'])} · Última: {_when(activity['last'])}</p>",
        ),
    ]

    cp_rows: list[list[Any]] = []
    for block in report["counterparties"]:
        for item in block["by_amount"]:
            cp_rows.append([block["asset"], item["address"], _num(item["amount"]), item["count"]])
    parts.append(
        _section(
            "Contrapartes externas por importe",
            _table(["Activo", "Dirección", "Importe", "Operaciones"], cp_rows)
            if cp_rows
            else "<p>Sin contrapartes externas.</p>",
        )
    )

    parts.append(
        _section(
            "Movimiento de mayor importe por activo",
            _table(
                ["Activo", "Fecha", "Dirección", "Contraparte", "Importe", "Hash"],
                [
                    [
                        m["asset"],
                        _when(m["occurred_at"]),
                        m["direction"],
                        m["counterparty"] or "—",
                        _num(m["amount"]),
                        m["tx_hash"],
                    ]
                    for m in report["largest_movements"]
                ],
            ),
        )
    )
    parts.append(
        _section(
            "Transferencias internas entre carteras propias",
            _table(
                ["Activo", "Número", "Importe", "Enviadas", "Recibidas"],
                [
                    [t["asset"], t["count"], _num(t["amount"]), t["sent"], t["received"]]
                    for t in report["internal_transfers"]
                ],
            ),
        )
    )
    parts.append(
        _section(
            "Vinculación y sincronización",
            f"<p>Movimientos sin vincular a operaciones: {_esc(report['unlinked_count'])}</p>".join(
                f"<p>Estado de la última sincronización de {_esc(sync['network'])}: "
                f"{_esc(sync['status'])}</p>"
                for sync in report["last_syncs"]
            ),
        )
    )
    parts.append(sync_line)
    return "".join(parts)


def _sync_line(sync: dict[str, Any]) -> str:
    """Línea de la última sincronización de una red, con su error saneado si lo hay."""
    line = (
        f"<p>Última sincronización de {_esc(sync['network'])}: "
        f"{_esc(sync['status'])} · {_when(sync['finished_at'])}</p>"
    )
    if sync["error_summary"]:
        line += f"<p>Último error de sincronización: {_esc(redact_text(sync['error_summary']))}</p>"
    return line


def render_error(exc: Exception, action: str = "cargar la cartera") -> str:
    """Muestra el error saneado: sin credenciales y con las direcciones abreviadas.

    ``action`` nombra lo que fallaba, por ejemplo «sincronizar la cartera».
    """
    message = _abbreviate_addresses(redact_text(str(exc)))
    return f"<p><strong>Error al {_esc(action)}:</strong> {_esc(message)}</p>"


_STATUS_LABELS = {
    "completed": "completada",
    "failed": "fallida",
    "running": "en curso",
}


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
        message = _abbreviate_addresses(redact_text(str(result["error_summary"])))
        lines.append(f"<p>Error: {_esc(message)}</p>")
    return "".join(lines)


def _block(number: int | None) -> str:
    return "—" if number is None else str(number)


def _wallet_label(wallet: dict[str, Any]) -> str:
    name = wallet["alias"] or "Sin alias"
    networks = ", ".join(wallet["networks"]) or "sin redes"
    return f"{name} · {networks} · {_abbrev(wallet['display_address'])}"


def build_wallet_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Construye el selector de carteras propias y la vista de la cartera elegida.

    Cada cambio de selección vuelve a pedir el informe al servicio y reemplaza el contenido
    del mismo ``widgets.Output``. Un error se muestra saneado y no deja cifras parciales.
    """
    settings = settings or get_settings()
    engine = ensure_schema(settings.database_url)

    with Session(engine) as session:
        wallets = WalletService(session, settings).own_wallets()

    if not wallets:
        return widgets.VBox(
            [
                widgets.HTML(
                    value="<h3>Explorador de carteras</h3>"
                    "<p>No hay carteras propias guardadas. Regístralas desde la pestaña "
                    "Wallets del tablero.</p>"
                )
            ],
            layout={"padding": "8px"},
        )

    selector = widgets.Dropdown(
        options=[(_wallet_label(w), w["id"]) for w in wallets],
        value=wallets[0]["id"],
        description="Cartera",
    )
    sync_button = widgets.Button(description="Sincronizar cartera", icon="refresh")
    sync_view = widgets.HTML(value="")
    out = widgets.Output()

    def _render(wallet_id: int) -> None:
        try:
            with Session(engine) as session:
                report = WalletService(session, settings).wallet_report(wallet_id)
            text = render_wallet_report(report)
        except Exception as exc:
            text = render_error(exc)
        with out:
            clear_output(wait=True)
            display(widgets.HTML(value=text))

    def _on_sync(_button: widgets.Button) -> None:
        """Sincroniza la cartera elegida y refresca su informe al terminar."""
        wallet_id = selector.value
        sync_button.disabled = True
        try:
            with Session(engine) as session:
                result = WalletService(session, settings).sync_wallet(wallet_id)
            sync_view.value = render_sync_result(result)
        except Exception as exc:
            sync_view.value = render_error(exc, "sincronizar la cartera")
        finally:
            sync_button.disabled = False
        _render(wallet_id)

    def _on_change(change: dict[str, Any]) -> None:
        if change["name"] == "value" and change["new"] is not None:
            sync_view.value = ""
            _render(change["new"])

    selector.observe(_on_change, names="value")
    sync_button.on_click(_on_sync)
    _render(selector.value)
    return widgets.VBox(
        [
            widgets.HTML(value="<h3>Explorador de carteras</h3>"),
            selector,
            sync_button,
            sync_view,
            out,
        ],
        layout={"padding": "8px"},
    )


def show_wallet_explorer(settings: Settings | None = None) -> widgets.VBox:
    """Devuelve el explorador; Jupyter lo muestra como resultado de la celda."""
    return build_wallet_explorer(settings)
