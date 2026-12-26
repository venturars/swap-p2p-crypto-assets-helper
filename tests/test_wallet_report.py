"""Explorador de carteras: servicio de informe por cartera y capa de presentación.

Cubre ``WalletService.own_wallets``, ``WalletService.wallet_report`` (saldo por cartera,
transferencias internas, autotransferencia, estadísticas, errores y vínculos) y las funciones
puras de ``ui/wallet_explorer.py``, además de la regla de dependencias de ``ui``.
"""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.errors import NotFoundError
from crypto_manager.operations.schemas import OperationCreate, OperationType
from crypto_manager.operations.service import (
    AccountingService,
    OperationService,
    WalletService,
)
from crypto_manager.ui import wallet_explorer
from crypto_manager.ui.wallet_explorer import (
    build_wallet_explorer,
    render_error,
    render_wallet_report,
)

CHAIN_BASE = 8453
CHAIN_ETH = 1
UPPER_ADDRESS_PREFIX = "0x"

_SEQ = {"log": 0}


def _addr(char: str) -> str:
    """Dirección de prueba en minúsculas: 0x seguido de 40 caracteres iguales."""
    return "0x" + char * 40


def _contrato(code: str) -> str:
    """Contrato de prueba distinto por activo: 0x seguido de 40 caracteres hex."""
    return "0x" + code.lower().encode().hex().ljust(40, "0")[:40]


def _asset(session: Session, code: str) -> tuple[Asset, Token]:
    """Devuelve el activo y su token, creándolos la primera vez que se usa el código."""
    asset = session.scalars(select(Asset).where(Asset.code == code)).first()
    if asset is None:
        asset = Asset(code=code, name=code, asset_type="crypto", decimals=6)
        session.add(asset)
        session.flush()
        token = Token(
            chain_id=CHAIN_BASE,
            contract_address=_contrato(code),
            original_address=_contrato(code),
            symbol=code,
            decimals=6,
            asset_id=asset.id,
            is_native_issuance=False,
        )
        session.add(token)
        session.flush()
    token = session.scalars(select(Token).where(Token.asset_id == asset.id)).one()
    return asset, token


def _wallet(
    session: Session,
    address: str,
    *,
    chain_id: int = CHAIN_BASE,
    label: str | None = None,
    own: bool = True,
) -> Wallet:
    """Cartera con una red; ``label`` es su alias y ``own=False`` la da de baja."""
    wallet = Wallet(
        alias=label or "Sin alias",
        address=address,
        display_address=address[:6] + "…" + address[-4:],
        is_active=own,
    )
    session.add(wallet)
    session.flush()
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=chain_id))
    session.flush()
    return wallet


def _tx(
    session: Session,
    wallet: Wallet,
    *,
    code: str = "USDC",
    direction: str,
    amount: str,
    to: str | None = None,
    frm: str | None = None,
    day: int = 1,
    status: str = "confirmed",
    reorged: datetime | None = None,
    operation_id: str | None = None,
    chain_id: int | None = None,
) -> BlockchainTransaction:
    asset, token = _asset(session, code)
    _SEQ["log"] += 1
    chain = chain_id or CHAIN_BASE
    tx = BlockchainTransaction(
        chain_id=chain,
        tx_hash="0x" + format(_SEQ["log"], "064x"),
        log_index=_SEQ["log"],
        block_number=100 + _SEQ["log"],
        block_timestamp=datetime(2026, 3, day, 12, 0, tzinfo=UTC),
        token_id=token.id,
        asset_id=asset.id,
        wallet_id=wallet.id,
        direction=direction,
        from_address=frm,
        to_address=to,
        amount=Decimal(amount),
        confirmation_status=status,
        reorged_at=reorged,
        operation_id=operation_id,
    )
    session.add(tx)
    session.flush()
    return tx


def _report(session: Session, settings: Settings, wallet: Wallet) -> dict[str, Any]:
    return WalletService(session, settings).wallet_report(wallet.id)


def _balance(report: dict[str, Any], asset: str) -> dict[str, Any]:
    return next(b for b in report["balances"] if b["asset"] == asset)


def test_own_wallets_lista_solo_activas_por_id(session: Session, settings: Settings) -> None:
    base = _wallet(session, _addr("b"), label="Base principal")
    _wallet(session, _addr("e"), chain_id=CHAIN_ETH, label=None)
    _wallet(session, _addr("f"), label="Ajena", own=False)
    session.commit()

    wallets = WalletService(session, settings).own_wallets()

    assert [w["alias"] for w in wallets] == ["Base principal", "Sin alias"]
    assert wallets[0] == {
        "id": base.id,
        "alias": "Base principal",
        "networks": ["base"],
        "display_address": base.display_address,
    }
    assert wallets[1]["networks"] == [str(CHAIN_ETH)]
    assert all("Ajena" != w["alias"] for w in wallets)


def test_transferencia_interna_descuenta_origen_y_abona_destino(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    b = _wallet(session, _addr("b"), label="B")
    _tx(session, a, direction="incoming", amount="10", frm=_addr("x"), to=_addr("a"))
    _tx(session, a, direction="outgoing", amount="1.5", to=_addr("b"), frm=_addr("a"))
    session.commit()

    rep_a = _report(session, settings, a)
    rep_b = _report(session, settings, b)

    bal_a = _balance(rep_a, "USDC")
    assert bal_a["salidas"] == Decimal("1.5")
    assert bal_a["entradas"] == Decimal("10")
    assert bal_a["saldo"] == Decimal("8.5")
    assert _balance(rep_b, "USDC")["entradas"] == Decimal("1.5")
    assert _balance(rep_b, "USDC")["saldo"] == Decimal("1.5")
    assert _balance(rep_b, "USDC")["salidas"] == Decimal("0")
    assert rep_a["internal_transfers"][0]["sent"] == 1
    assert rep_b["internal_transfers"][0]["received"] == 1

    suma = bal_a["saldo"] + _balance(rep_b, "USDC")["saldo"]
    agregado = AccountingService(session)._asset_balances()["USDC"][CHAIN_BASE]
    assert suma == agregado == Decimal("10")


def test_cartera_sin_movimientos_devuelve_aviso_sin_cifras(
    session: Session, settings: Settings
) -> None:
    vacia = _wallet(session, _addr("d"), label="Vacía")
    session.commit()

    report = _report(session, settings, vacia)

    assert report["has_movements"] is False
    assert report["balances"] == []
    assert report["counterparties"] == []
    assert report["largest_movements"] == []
    assert report["internal_transfers"] == []
    assert report["activity"] == {"first": None, "last": None}
    assert report["unlinked_count"] == 0
    assert report["last_syncs"] == [
        {"network": "base", "status": "not_run", "finished_at": None, "error_summary": None}
    ]

    html_text = render_wallet_report(report)
    assert "no tiene movimientos confirmados" in html_text
    assert "Saldos por activo" not in html_text


def test_autotransferencia_no_cambia_saldo(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="4", frm=_addr("x"), to=_addr("a"))
    _tx(session, a, direction="outgoing", amount="2", to=_addr("a"), frm=_addr("a"))
    session.commit()

    report = _report(session, settings, a)

    bal = _balance(report, "USDC")
    assert bal["saldo"] == Decimal("4")
    assert bal["entradas"] == Decimal("6")
    assert bal["salidas"] == Decimal("2")
    internal = report["internal_transfers"][0]
    assert internal["sent"] == 1
    assert internal["received"] == 0
    assert internal["count"] == 1
    # La propia dirección nunca es contraparte; solo aparece el emisor externo de la entrada.
    contrapartes = report["counterparties"][0]["by_amount"]
    assert [(c["address"], c["amount"]) for c in contrapartes] == [(_addr("x"), Decimal("4"))]


def test_solo_cuentan_confirmados_y_no_revertidos(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="5", frm=_addr("x"), to=_addr("a"))
    _tx(
        session,
        a,
        direction="incoming",
        amount="7",
        frm=_addr("y"),
        to=_addr("a"),
        status="pending",
    )
    _tx(
        session,
        a,
        direction="incoming",
        amount="3",
        frm=_addr("z"),
        to=_addr("a"),
        reorged=datetime(2026, 3, 2, tzinfo=UTC),
    )
    session.commit()

    report = _report(session, settings, a)

    bal = _balance(report, "USDC")
    assert bal["entradas"] == Decimal("5")
    assert bal["saldo"] == Decimal("5")
    assert bal["movimientos"] == 1


def test_contrapartes_mayor_movimiento_y_estadisticas_por_activo(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    b = _wallet(session, _addr("b"), label="B")
    x, y, z = _addr("1"), _addr("2"), _addr("3")
    _tx(session, a, direction="incoming", amount="100", frm=x, to=_addr("a"), day=1)
    _tx(session, a, direction="incoming", amount="50", frm=x, to=_addr("a"), day=2)
    _tx(session, a, direction="incoming", amount="120", frm=y, to=_addr("a"), day=3)
    _tx(session, a, direction="outgoing", amount="30", to=z, frm=_addr("a"), day=4)
    _tx(session, a, direction="outgoing", amount="10", to=b.address, frm=_addr("a"), day=5)
    _tx(session, a, code="ETH_BASE", direction="outgoing", amount="0.5", to=z, frm=_addr("a"))
    session.commit()

    report = _report(session, settings, a)

    usdc = _balance(report, "USDC")
    assert isinstance(usdc["entradas"], Decimal)
    assert isinstance(usdc["salidas"], Decimal)
    assert isinstance(usdc["saldo"], Decimal)
    assert usdc["entradas"] == Decimal("270")
    assert usdc["salidas"] == Decimal("40")
    assert usdc["saldo"] == Decimal("230")
    assert usdc["movimientos"] == 5
    assert isinstance(usdc["movimientos"], int)
    assert _balance(report, "ETH_BASE")["salidas"] == Decimal("0.5")

    cp = {c["asset"]: c for c in report["counterparties"]}
    by_amount = [(i["address"], i["amount"], i["count"]) for i in cp["USDC"]["by_amount"]]
    assert by_amount == [(x, Decimal("150"), 2), (y, Decimal("120"), 1), (z, Decimal("30"), 1)]
    by_count = [(i["address"], i["count"]) for i in cp["USDC"]["by_count"]]
    assert by_count == [(x, 2), (y, 1), (z, 1)]
    assert all(i["address"] != b.address for i in cp["USDC"]["by_amount"])

    largest = {m["asset"]: m for m in report["largest_movements"]}
    assert largest["USDC"]["amount"] == Decimal("120")
    assert largest["USDC"]["direction"] == "incoming"
    assert largest["USDC"]["counterparty"] == y
    assert largest["USDC"]["occurred_at"] == settings.display_dt(
        datetime(2026, 3, 3, 12, 0, tzinfo=UTC)
    )
    assert largest["USDC"]["tx_hash"].startswith("0x")
    assert len(largest["USDC"]["tx_hash"]) == 66

    assert report["activity"]["first"] == settings.display_dt(
        datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    )
    assert report["activity"]["last"] == settings.display_dt(
        datetime(2026, 3, 5, 12, 0, tzinfo=UTC)
    )


def test_movimientos_sin_vincular_y_ultima_sincronizacion(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    operacion = OperationService(session).create_operation(
        OperationCreate(
            operation_type=OperationType.OTHER,
            occurred_at=datetime(2026, 3, 1, tzinfo=UTC),
        )
    )
    _tx(session, a, direction="incoming", amount="1", frm=_addr("x"), to=_addr("a"))
    _tx(session, a, direction="incoming", amount="2", frm=_addr("x"), to=_addr("a"))
    _tx(
        session,
        a,
        direction="incoming",
        amount="3",
        frm=_addr("x"),
        to=_addr("a"),
        operation_id=operacion.id,
    )
    session.add_all(
        [
            SyncHistory(
                source_type="blockchain",
                target="base",
                status="completed",
                finished_at=datetime(2026, 3, 1, tzinfo=UTC),
            ),
            SyncHistory(
                source_type="blockchain",
                target="base",
                status="failed",
                error_summary="Fallo de red",
                finished_at=datetime(2026, 3, 2, tzinfo=UTC),
            ),
            SyncHistory(
                source_type="blockchain",
                target="ethereum",
                status="completed",
                finished_at=datetime(2026, 3, 9, tzinfo=UTC),
            ),
        ]
    )
    session.commit()

    report = _report(session, settings, a)

    assert report["unlinked_count"] == 2
    (sync,) = report["last_syncs"]
    assert sync["network"] == "base"
    assert sync["status"] == "failed"
    assert sync["error_summary"] == "Fallo de red"
    assert sync["finished_at"] == settings.display_dt(datetime(2026, 3, 2, tzinfo=UTC))


def test_cartera_no_valida_lanza_not_found(session: Session, settings: Settings) -> None:
    ajena = _wallet(session, _addr("f"), label="Ajena", own=False)
    session.commit()
    service = WalletService(session, settings)

    with pytest.raises(NotFoundError) as inexistente:
        service.wallet_report(999_999)
    with pytest.raises(NotFoundError) as no_propia:
        service.wallet_report(ajena.id)

    assert "Cartera 999999 no encontrada" in str(inexistente.value)
    assert ajena.address not in str(no_propia.value)
    assert "0x" not in str(no_propia.value)


def test_movimiento_sin_direcciones_no_rompe_el_calculo(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="4", frm=None, to=None)
    _tx(session, a, direction="outgoing", amount="1", to=None, frm=None)
    session.commit()

    report = _report(session, settings, a)

    bal = _balance(report, "USDC")
    assert bal["entradas"] == Decimal("4")
    assert bal["salidas"] == Decimal("1")
    assert bal["movimientos"] == 2
    assert report["counterparties"][0]["by_amount"] == []
    assert report["internal_transfers"][0]["count"] == 0


def test_direccion_interna_ignora_mayusculas(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    b = _wallet(session, _addr("b"), label="B")
    mayusculas = UPPER_ADDRESS_PREFIX + b.address[2:].upper()
    _tx(session, a, direction="outgoing", amount="2", to=mayusculas, frm=_addr("a"))
    session.commit()

    rep_a = _report(session, settings, a)
    rep_b = _report(session, settings, b)

    assert rep_a["internal_transfers"][0]["sent"] == 1
    assert rep_a["internal_transfers"][0]["amount"] == Decimal("2")
    assert rep_a["counterparties"][0]["by_amount"] == []
    assert _balance(rep_b, "USDC")["entradas"] == Decimal("2")
    assert rep_b["internal_transfers"][0]["received"] == 1


def test_sin_sincronizacion_devuelve_not_run(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import crypto_manager.blockchain.rpc as rpc_module

    def _no_rpc(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("El informe no debe llamar al RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", _no_rpc)
    p = _wallet(session, _addr("p"), chain_id=137, label="Polygon")
    _tx(session, p, direction="incoming", amount="1", frm=_addr("x"), to=_addr("p"), chain_id=137)
    session.commit()

    report = _report(session, settings, p)

    (sync,) = report["last_syncs"]
    assert sync["status"] == "not_run"
    assert sync["finished_at"] is None


def test_error_se_muestra_saneado(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    secreto = "api_key=clave-secreta-123"
    direccion = _addr("e")
    exc = RuntimeError(f"Fallo al leer {direccion} con {secreto}")

    texto = render_error(exc)

    assert "clave-secreta-123" not in texto
    assert direccion not in texto
    assert "0xeeee…eeee" in texto
    assert "Error al cargar la cartera" in texto

    mostrado: list[Any] = []
    monkeypatch.setattr(wallet_explorer, "display", lambda widget: mostrado.append(widget))
    monkeypatch.setattr(wallet_explorer, "clear_output", lambda **_kw: None)
    monkeypatch.setattr(
        "crypto_manager.operations.service.WalletService.wallet_report",
        lambda self, wallet_id: (_ for _ in ()).throw(exc),
    )
    monkeypatch.setattr(
        "crypto_manager.operations.service.WalletService.own_wallets",
        lambda self: [
            {
                "id": 1,
                "alias": "X",
                "networks": ["base"],
                "display_address": "0xaaaa…aaaa",
            }
        ],
    )

    build_wallet_explorer(settings)

    assert mostrado, "El explorador debe pintar el error"
    assert "clave-secreta-123" not in mostrado[-1].value
    assert "Error al cargar la cartera" in mostrado[-1].value


def test_render_escapa_valores_de_la_base(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="<script>x</script>")
    _tx(session, a, direction="incoming", amount="1", frm=_addr("x"), to=_addr("a"))
    session.commit()

    texto = render_wallet_report(_report(session, settings, a))

    assert "<script>x</script>" not in texto
    assert "&lt;script&gt;x&lt;/script&gt;" in texto


def test_build_wallet_explorer_sin_carteras(settings: Settings) -> None:
    widget = build_wallet_explorer(settings)

    assert isinstance(widget, widgets.VBox)
    textos = [c.value for c in widget.children if isinstance(c, widgets.HTML)]
    assert any("No hay carteras propias" in t for t in textos)


def test_build_wallet_explorer_cambia_de_cartera(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = _wallet(session, _addr("a"), label="Alfa")
    b = _wallet(session, _addr("b"), label="Beta")
    _tx(session, a, direction="incoming", amount="3", frm=_addr("x"), to=_addr("a"))
    _tx(session, b, direction="incoming", amount="8", frm=_addr("x"), to=_addr("b"))
    session.commit()
    session.close()

    mostrado: list[Any] = []
    monkeypatch.setattr(wallet_explorer, "display", lambda widget: mostrado.append(widget))
    monkeypatch.setattr(wallet_explorer, "clear_output", lambda **_kw: None)

    widget = build_wallet_explorer(settings)
    selector = next(c for c in widget.children if isinstance(c, widgets.Dropdown))
    assert selector.value == a.id
    assert "Alfa" in mostrado[-1].value

    selector.value = b.id

    assert "Beta" in mostrado[-1].value
    assert "8" in mostrado[-1].value


def _walk_imports(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modulos: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modulos.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modulos.append(node.module)
    return modulos


def test_ui_no_importa_modelos_ni_web3() -> None:
    ui_dir = Path(wallet_explorer.__file__).parent
    prohibidos = ("crypto_manager.models", "crypto_manager.blockchain", "crypto_manager.banking")
    for fichero in sorted(ui_dir.glob("*.py")):
        for modulo in _walk_imports(fichero):
            assert not modulo.startswith(prohibidos), f"{fichero.name} importa {modulo}"
            assert modulo.split(".")[0] != "web3", f"{fichero.name} importa web3"


def test_cuaderno_explorador_tiene_una_celda_de_arranque() -> None:
    import json

    ruta = Path(wallet_explorer.__file__).with_suffix(".ipynb")
    cuaderno = json.loads(ruta.read_text(encoding="utf-8"))
    fuentes = [
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "code"
    ]
    # La persona puede añadir celdas vacías al ejecutar el cuaderno: basta con una celda de arranque.
    arranques = [f for f in fuentes if "show_wallet_explorer()" in f]
    assert arranques, "El cuaderno debe tener una celda que llame a show_wallet_explorer()"
    assert "from crypto_manager.ui import show_wallet_explorer" in arranques[0]
