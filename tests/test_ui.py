"""Contrato del tablero ipywidgets con la base de datos temporal."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.blockchain.networks import NetworkConfig
from crypto_manager.blockchain.sync import ensure_chain_token
from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, Document, Operation, Wallet, WalletNetwork, WalletToken
from crypto_manager.operations.schemas import CashMovementCreate
from crypto_manager.operations.service import CashService
from crypto_manager.ui.dashboard import build_dashboard

EXPECTED_TITLES = [
    "Dashboard",
    "Operaciones",
    "Banca",
    "Wallets",
    "Efectivo",
    "Conciliación",
    "Fiscalidad",
    "Documentos",
]


CONTRACT_BY_CHAIN = {
    8453: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    137: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
}
NETWORK_BY_CHAIN = {
    8453: NetworkConfig(
        chain_id=8453,
        name="base",
        rpc_env_var="BASE_RPC_URL",
        explorer="https://basescan.org",
        poa=False,
    ),
    137: NetworkConfig(
        chain_id=137,
        name="polygon",
        rpc_env_var="POLYGON_RPC_URL",
        explorer="https://polygonscan.com",
        poa=True,
    ),
}


def _walk(widget: widgets.Widget) -> Iterator[widgets.Widget]:
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _by_description(tab: widgets.Tab, cls: type, description: str) -> Any:
    for widget in _walk(tab):
        if isinstance(widget, cls) and widget.description == description:
            return widget
    raise AssertionError(f"No se encontró {cls.__name__} con descripción {description!r}")


def _button(tab: widgets.Tab, label: str) -> widgets.Button:
    for widget in _walk(tab):
        if isinstance(widget, widgets.Button) and widget.description == label:
            return widget
    raise AssertionError(f"No se encontró botón {label!r}")


def test_build_dashboard_devuelve_tab_con_8_pestanas_y_controles(
    settings: Settings,
) -> None:
    tab = build_dashboard(settings)
    assert isinstance(tab, widgets.Tab)
    assert len(tab.children) == 8
    assert [tab.get_title(i) for i in range(8)] == EXPECTED_TITLES
    all_widgets = list(_walk(tab))
    assert any(isinstance(w, widgets.Button) for w in all_widgets)
    assert any(isinstance(w, widgets.Text) for w in all_widgets)
    assert any(isinstance(w, widgets.Dropdown) for w in all_widgets)
    assert any(isinstance(w, widgets.DatePicker) for w in all_widgets)
    assert any(isinstance(w, widgets.FileUpload) for w in all_widgets)
    assert any(isinstance(w, widgets.Checkbox) for w in all_widgets)
    assert callable(getattr(tab, "refresh", None))


WALLET_A = "0x1111111111111111111111111111111111111111"
WALLET_B = "0x3333333333333333333333333333333333333333"


def _carteras_activas(
    session: Session,
    addresses: tuple[str, ...] = (WALLET_A, WALLET_B),
    chains: tuple[int, ...] = (8453, 137),
) -> None:
    """Crea carteras activas con sus redes y el USDC seguido en cada una, y confirma.

    Sustituye a la siembra desde la configuración: el tablero solo ve lo que hay en la base.
    """
    for number, address in enumerate(addresses, start=1):
        wallet = Wallet(
            alias=f"Cartera {number}",
            address=address,
            display_address=address,
            is_active=True,
        )
        wallet.networks = [WalletNetwork(chain_id=chain) for chain in chains]
        session.add(wallet)
        session.flush()
        for chain in chains:
            token = ensure_chain_token(session, chain, CONTRACT_BY_CHAIN[chain])
            session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
    session.commit()


def test_build_dashboard_no_crea_carteras(settings: Settings, session: Session) -> None:
    """Escenario 1 y CB-01: el tablero no siembra carteras; la base vacía sigue vacía."""
    from crypto_manager.models import Wallet

    tab = build_dashboard(settings)
    tab.refresh()

    assert session.scalars(select(Wallet)).all() == []
    textos = " ".join(w.value for w in _walk(tab) if isinstance(w, widgets.HTML))
    assert "No hay carteras propias registradas" in textos


def test_build_dashboard_con_activos_sincronizados_no_falla(
    settings: Settings, session: Session
) -> None:
    from crypto_manager.blockchain.sync import ensure_chain_token

    ensure_chain_token(session, 8453, CONTRACT_BY_CHAIN[8453])
    ensure_chain_token(session, 137, CONTRACT_BY_CHAIN[137])
    session.commit()

    tab = build_dashboard(settings)
    dropdown = _by_description(tab, widgets.Dropdown, "Activo")
    assert {label for label, _ in dropdown.options} >= {"USDC_BASE", "USDC_POLYGON"}


def test_callbacks_actualizacion_funcionan_con_bd_temporal(
    settings: Settings, services: SimpleNamespace, session: Session
) -> None:
    CashService(session).add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, tzinfo=UTC),
            amount_eur=Decimal("300.00"),
            direction="incoming",
            description="Efectivo inicial",
        )
    )
    session.commit()
    tab = build_dashboard(settings)

    tab.refresh()
    _button(tab, "Actualizar").click()
    _button(tab, "Filtrar").click()
    _button(tab, "Actualizar efectivo").click()
    _button(tab, "Listar").click()
    assert any("300.00" in w.value for w in _walk(tab) if isinstance(w, widgets.HTML))

    _by_description(tab, widgets.Text, "EUR").value = "120.50"
    _by_description(tab, widgets.Text, "Cantidad").value = "120.500000"
    _by_description(tab, widgets.Text, "Descripción").value = "Alta desde el tablero"
    _button(tab, "Dar de alta").click()
    session.expire_all()
    created = session.scalars(
        select(Operation).where(Operation.description == "Alta desde el tablero")
    ).all()
    assert len(created) == 1
    assert created[0].eur_amount == Decimal("120.50")

    _by_description(tab, widgets.Text, "Operación ID").value = created[0].id
    _by_description(tab, widgets.Dropdown, "Clasificación").value = "manual_review"
    _button(tab, "Cambiar clasificación").click()
    session.expire_all()
    assert session.get(Operation, created[0].id).tax_classification == "manual_review"
    assert session.scalars(select(AuditLog)).all()

    _by_description(tab, widgets.Text, "Importe EUR").value = "250.75"
    _button(tab, "Añadir movimiento").click()
    assert services.cash.cash_balance() == Decimal("550.75")

    upload = _by_description(tab, widgets.FileUpload, "Seleccionar")
    upload.value = (
        {
            "name": "nota.txt",
            "type": "text/plain",
            "size": 12,
            "content": memoryview(b"hola tablero\n"),
            "last_modified": datetime.now(UTC),
        },
    )
    _button(tab, "Subir").click()
    session.expire_all()
    docs = session.scalars(select(Document)).all()
    assert len(docs) == 1
    doc_id = docs[0].id
    _by_description(tab, widgets.Text, "Documento ID").value = doc_id
    _button(tab, "Descargar / vista previa").click()
    _by_description(tab, widgets.Checkbox, "Confirmo eliminación").value = True
    _button(tab, "Eliminar").click()
    session.expire_all()
    assert session.get(Document, doc_id) is None


def test_show_dashboard_devuelve_tab(settings: Settings) -> None:
    from crypto_manager.ui import show_dashboard

    tab = show_dashboard(settings)
    assert isinstance(tab, widgets.Tab)
    assert len(tab.children) == 8


class _FakeRpc:
    """RPC en memoria con un único Transfer entrante de 1,5 USDC en el bloque 60."""

    url = "https://rpc.example.test"
    max_block_range = 10000

    def block_number(self) -> int:
        return 100

    def block_timestamp(self, number: int) -> int:
        return int(datetime(2026, 1, 1, tzinfo=UTC).timestamp()) + number * 1800

    def get_logs(self, *, topics: list[Any], **_: Any) -> list[dict[str, Any]]:
        if topics[1] is not None:  # solo la consulta de entrantes devuelve el Transfer
            return []
        return [
            {
                "address": "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
                "topics": [
                    "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef",
                    "0x" + "0" * 24 + "9999999999999999999999999999999999999999",
                    "0x" + "0" * 24 + "1111111111111111111111111111111111111111",
                ],
                "data": "0x" + format(1_500_000, "064x"),
                "blockNumber": 60,
                "transactionHash": "0x" + "cd" * 32,
                "logIndex": 0,
            }
        ]


def test_pestana_wallets_muestra_movimientos_sincronizados(
    settings: Settings, session: Session
) -> None:
    """Sin movimientos, la pestaña Wallets muestra su estado vacío; con ellos, los lista."""
    from datetime import date

    from crypto_manager.blockchain.sync import sync_chain

    cfg = settings.model_copy(update={"chain_sync_start_date": date(2026, 1, 2)})
    _carteras_activas(session, addresses=(WALLET_A,), chains=(8453,))
    tab = build_dashboard(cfg)
    tab.refresh()
    html_vacio = " ".join(w.value for w in _walk(tab) if isinstance(w, widgets.HTML))
    assert "Sin movimientos sincronizados" in html_vacio
    assert WALLET_A in html_vacio.lower()

    sync_chain(session, cfg, _FakeRpc(), NETWORK_BY_CHAIN[8453])  # type: ignore[arg-type]
    session.commit()

    tab.refresh()
    html = " ".join(w.value for w in _walk(tab) if isinstance(w, widgets.HTML))
    assert "Movimientos recientes" in html
    assert "Sin movimientos sincronizados" not in html
    assert "1.500000" in html
    assert "0x9999999999999999999999999999999999999999" in html


def test_sincronizar_continua_con_la_red_siguiente_tras_un_error(
    settings: Settings,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """RF-15 y escenario 9: el error de la primera red se muestra y la segunda se sincroniza."""
    from crypto_manager.operations import errors
    from crypto_manager.operations.service import WalletService
    from crypto_manager.ui import dashboard

    _carteras_activas(session)
    cadenas = WalletService(session, settings).active_chain_ids()
    primera, segunda = cadenas[0], cadenas[1]
    sincronizadas: list[int] = []

    class _Falla(WalletService):
        def sync_chain(self, chain_id: int) -> dict[str, Any]:
            sincronizadas.append(chain_id)
            if chain_id == primera:
                raise errors.DomainError("CHAIN_SYNC_START_DATE no es válida")
            return {
                "chain_id": chain_id,
                "network": "red-b",
                "status": "completed",
                "records_inserted": 3,
                "records_skipped": 1,
            }

    monkeypatch.setattr(dashboard, "WalletService", _Falla)
    tab = build_dashboard(settings)
    _button(tab, "Sincronizar ahora").click()

    assert sincronizadas == [primera, segunda]
    salida = capsys.readouterr().out
    assert "CHAIN_SYNC_START_DATE no es válida" in salida
    assert "red-b: completed (insertados 3, omitidos 1)" in salida


def test_sincronizar_refresca_la_pestana_wallets(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 9 y RF-15: la pestaña Wallets se reconstruye tras cada red, también tras un error."""
    from crypto_manager.operations import errors
    from crypto_manager.operations.service import WalletService
    from crypto_manager.ui import dashboard

    _carteras_activas(session)
    cadenas = WalletService(session, settings).active_chain_ids()
    primera = cadenas[0]
    eventos: list[tuple[str, int | None]] = []

    class _Registra(WalletService):
        def sync_chain(self, chain_id: int) -> dict[str, Any]:
            eventos.append(("sync", chain_id))
            if chain_id == primera:
                raise errors.DomainError("configuración no válida")
            return {"chain_id": chain_id, "status": "completed"}

        def overview(self, limit: int = 200) -> dict[str, Any]:
            eventos.append(("overview", None))
            return super().overview(limit)

    monkeypatch.setattr(dashboard, "WalletService", _Registra)
    tab = build_dashboard(settings)
    eventos.clear()
    _button(tab, "Sincronizar ahora").click()

    esperado: list[tuple[str, int | None]] = []
    for chain_id in cadenas:
        esperado += [("sync", chain_id), ("overview", None)]
    assert eventos == esperado
