"""Explorador de carteras: servicio de resumen, lista, búsqueda, volumen y actividad.

Cubre ``WalletService.own_wallets``, ``wallet_summary``, ``wallet_transactions``,
``wallet_volume`` y ``sync_wallet`` (validación de red y fallo parcial), además de la cabecera
de ``render_wallet_summary`` para el caso sin movimientos. La presentación y la interacción
están en ``test_wallet_explorer_ui.py``.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_blockchain_sync import FakeRpc, _cfg

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.sync import wallet_sync_target
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    CatalogToken,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.errors import DomainError, ExternalError, NotFoundError
from crypto_manager.operations.schemas import WalletTransactionFilter
from crypto_manager.operations.service import WalletService, explorer_tx_url
from crypto_manager.ui.wallet_explorer import render_wallet_summary

CHAIN_BASE = 8453
CHAIN_POLYGON = 137
CHAIN_ETH = 1


@pytest.fixture(autouse=True)
def _fx_rate_fijo(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tipo EUR/USD fijo 1:1 en las pruebas del explorador, sin salir a la red."""
    monkeypatch.setattr(
        FrankfurterFxClient,
        "get_rate",
        lambda self, *args, **kwargs: {
            "date": date(2026, 6, 10),
            "base": "EUR",
            "quote": "USD",
            "rate": Decimal("1"),
            "source": "frankfurter",
            "provider": "ecb",
            "cached": True,
        },
    )


def _addr(char: str) -> str:
    """Dirección de prueba en minúsculas: 0x seguido de 40 caracteres iguales."""
    return "0x" + char * 40


def _contrato(code: str) -> str:
    """Contrato de prueba distinto por activo: 0x seguido de 40 caracteres hex."""
    return "0x" + code.lower().encode().hex().ljust(40, "0")[:40]


def _asset(session: Session, code: str) -> tuple[Asset, Token]:
    """Activo y token de prueba, creados la primera vez que se usa el código."""
    asset = session.scalars(select(Asset).where(Asset.code == code)).first()
    if asset is None:
        asset = Asset(code=code, name=code, asset_type="crypto", decimals=6)
        session.add(asset)
        session.flush()
        session.add(
            Token(
                chain_id=CHAIN_BASE,
                contract_address=_contrato(code),
                original_address=_contrato(code),
                symbol=code,
                decimals=6,
                asset_id=asset.id,
                is_native_issuance=False,
            )
        )
        session.flush()
    token = session.scalars(select(Token).where(Token.asset_id == asset.id)).one()
    return asset, token


def _wallet(
    session: Session,
    address: str,
    *,
    label: str | None = None,
    own: bool = True,
    chain_id: int = CHAIN_BASE,
) -> Wallet:
    """Cartera con una red; ``own=False`` la da de baja."""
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


def _red(session: Session, wallet: Wallet, chain_id: int) -> None:
    """Añade una red a una cartera ya creada."""
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=chain_id))
    session.flush()


_SEQ = {"log": 0}


def _tx(
    session: Session,
    wallet: Wallet,
    *,
    code: str = "USDC_BASE",
    direction: str,
    amount: str,
    to: str | None = None,
    frm: str | None = None,
    day: int = 1,
    status: str = "confirmed",
    reorged: datetime | None = None,
    operation_id: str | None = None,
    chain_id: int = CHAIN_BASE,
) -> BlockchainTransaction:
    """Movimiento de prueba en marzo de 2026, a mediodía UTC del ``day`` indicado."""
    asset, token = _asset(session, code)
    _SEQ["log"] += 1
    tx = BlockchainTransaction(
        chain_id=chain_id,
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


def _service(session: Session, settings: Settings) -> WalletService:
    return WalletService(session, settings)


def _por_red(summary: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {n["chain_id"]: n for n in summary["by_network"]}


def _por_moneda(red: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {a["asset"]: a for a in red["assets"]}


def _ids(rows: list[dict[str, Any]]) -> list[int]:
    return [r["id"] for r in rows]


def _sin_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    def _no_rpc(**_kwargs: object) -> None:
        raise AssertionError("Esta operación no debe llamar al RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", _no_rpc)


def test_own_wallets_lista_solo_activas_por_id(session: Session, settings: Settings) -> None:
    base = _wallet(session, _addr("b"), label="Base principal")
    _wallet(session, _addr("e"), chain_id=CHAIN_ETH, label=None)
    _wallet(session, _addr("f"), label="Ajena", own=False)
    session.commit()

    wallets = _service(session, settings).own_wallets()

    assert [w["alias"] for w in wallets] == ["Base principal", "Sin alias"]
    assert wallets[0] == {
        "id": base.id,
        "alias": "Base principal",
        "networks": ["base"],
        "display_address": base.display_address,
    }
    assert wallets[1]["networks"] == [str(CHAIN_ETH)]


def test_resumen_valora_usdc_y_omite_otras_monedas(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _red(session, a, CHAIN_POLYGON)
    _tx(session, a, direction="incoming", amount="10", frm=_addr("x"), to=_addr("a"), day=1)
    _tx(session, a, direction="outgoing", amount="4", to=_addr("z"), frm=_addr("a"), day=2)
    _tx(
        session, a, code="ETH_BASE", direction="incoming", amount="2", frm=_addr("x"), to=_addr("a")
    )
    _tx(
        session,
        a,
        code="USDC_POLYGON",
        chain_id=CHAIN_POLYGON,
        direction="incoming",
        amount="5",
        frm=_addr("x"),
        to=_addr("a"),
        day=4,
    )
    session.commit()

    summary = _service(session, settings).wallet_summary(a.id)

    base = _por_moneda(_por_red(summary)[CHAIN_BASE])
    usdc = base["USDC_BASE"]
    assert usdc["entradas"] == Decimal("10")
    assert usdc["salidas"] == Decimal("4")
    assert usdc["saldo"] == Decimal("6")
    assert isinstance(usdc["eur_value"], Decimal)
    assert usdc["eur_value"] == Decimal("6")
    assert base["ETH_BASE"]["saldo"] == Decimal("2")
    assert base["ETH_BASE"]["eur_value"] is None
    assert _por_red(summary)[CHAIN_BASE]["eur_total"] == Decimal("6")
    assert _por_moneda(_por_red(summary)[CHAIN_POLYGON])["USDC_POLYGON"]["eur_value"] == Decimal(
        "5"
    )
    assert summary["eur_total"] == Decimal("11")


def test_sin_monedas_valorables_el_total_no_tiene_valor(
    session: Session, settings: Settings
) -> None:
    b = _wallet(session, _addr("b"), label="Solo ETH")
    _tx(
        session, b, code="ETH_BASE", direction="incoming", amount="3", frm=_addr("x"), to=_addr("b")
    )
    session.commit()

    summary = _service(session, settings).wallet_summary(b.id)

    assert summary["eur_total"] is None
    assert _por_red(summary)[CHAIN_BASE]["eur_total"] is None
    assert _por_moneda(_por_red(summary)[CHAIN_BASE])["ETH_BASE"]["eur_value"] is None


def test_resumen_cuenta_transacciones_confirmadas(session: Session, settings: Settings) -> None:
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
    service = _service(session, settings)

    summary = service.wallet_summary(a.id)

    assert summary["transaction_count"] == 1
    assert summary["has_movements"] is True
    assert len(service.wallet_transactions(a.id)) == summary["transaction_count"]
    assert _por_moneda(_por_red(summary)[CHAIN_BASE])["USDC_BASE"]["saldo"] == Decimal("5")


def test_lista_filtra_por_moneda_y_red_y_ordena(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _red(session, a, CHAIN_POLYGON)
    t1 = _tx(session, a, direction="incoming", amount="5", frm=_addr("x"), to=_addr("a"), day=1)
    t2 = _tx(session, a, direction="outgoing", amount="3", to=_addr("z"), frm=_addr("a"), day=2)
    t3 = _tx(
        session,
        a,
        code="USDC_POLYGON",
        chain_id=CHAIN_POLYGON,
        direction="incoming",
        amount="7",
        frm=_addr("x"),
        to=_addr("a"),
        day=3,
    )
    t4 = _tx(
        session,
        a,
        code="ETH_BASE",
        direction="incoming",
        amount="1",
        frm=_addr("x"),
        to=_addr("a"),
        day=4,
    )
    session.commit()
    service = _service(session, settings)

    por_moneda = service.wallet_transactions(a.id, WalletTransactionFilter(asset="USDC_BASE"))
    assert _ids(por_moneda) == [t2.id, t1.id]
    por_red = service.wallet_transactions(a.id, WalletTransactionFilter(chain_id=CHAIN_POLYGON))
    assert _ids(por_red) == [t3.id]

    # Por defecto, el tiempo descendente.
    assert _ids(service.wallet_transactions(a.id)) == [t4.id, t3.id, t2.id, t1.id]
    assert _ids(service.wallet_transactions(a.id, sort_by="time", descending=False)) == [
        t1.id,
        t2.id,
        t3.id,
        t4.id,
    ]
    # Moneda y red en orden alfabético; empates por id.
    assert _ids(service.wallet_transactions(a.id, sort_by="asset", descending=False)) == [
        t4.id,
        t1.id,
        t2.id,
        t3.id,
    ]
    assert _ids(service.wallet_transactions(a.id, sort_by="network", descending=False)) == [
        t1.id,
        t2.id,
        t4.id,
        t3.id,
    ]


def test_busqueda_por_direccion_hash_importe_fechas_y_sentido(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    s1 = _tx(session, a, direction="incoming", amount="2", frm=_addr("1"), to=_addr("a"), day=1)
    s2 = _tx(session, a, direction="outgoing", amount="5", to=_addr("2"), frm=_addr("a"), day=2)
    s3 = _tx(session, a, direction="incoming", amount="2", frm=_addr("3"), to=_addr("a"), day=3)
    session.commit()
    service = _service(session, settings)

    def _buscar(**criterios: Any) -> list[int]:
        return _ids(service.wallet_transactions(a.id, WalletTransactionFilter(**criterios)))

    assert _buscar(counterparty=_addr("2")) == [s2.id]
    assert _buscar(counterparty="2222") == [s2.id]
    assert _buscar(counterparty=_addr("2").upper()) == [s2.id]
    assert _buscar(tx_hash=s3.tx_hash.upper()) == [s3.id]
    # Orden por defecto: tiempo descendente.
    assert _buscar(amount=Decimal("2")) == [s3.id, s1.id]
    assert _buscar(date_from=date(2026, 3, 2), date_to=date(2026, 3, 2)) == [s2.id]
    assert _buscar(date_from=date(2026, 3, 1), date_to=date(2026, 3, 2)) == [s2.id, s1.id]
    assert _buscar(direction="recibida") == [s3.id, s1.id]
    assert _buscar(direction="enviada") == [s2.id]
    assert _buscar(amount=Decimal("2"), direction="recibida", counterparty=_addr("3")) == [s3.id]
    assert _buscar(counterparty=_addr("9")) == []


def test_filtro_rechaza_float_en_importe() -> None:
    with pytest.raises(ValidationError):
        WalletTransactionFilter(amount=1.5)  # type: ignore[arg-type]


def test_filtro_de_fechas_invertido_lanza_dominio(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="1", frm=_addr("x"), to=_addr("a"))
    session.commit()
    flt = WalletTransactionFilter(date_from=date(2026, 3, 3), date_to=date(2026, 3, 1))

    with pytest.raises(DomainError) as excinfo:
        _service(session, settings).wallet_transactions(a.id, flt)

    assert excinfo.value.code == "FILTRO_NO_VALIDO"


def test_filtro_de_moneda_y_otra_red_se_rechaza(session: Session, settings: Settings) -> None:
    """Una moneda del catálogo no puede filtrarse junto a una red a la que no pertenece."""
    session.add(
        CatalogToken(
            chain_id=CHAIN_BASE,
            contract_address=_contrato("USDT_BASE"),
            symbol="USDT",
            decimals=6,
            asset_code="USDT_BASE",
            activo=True,
        )
    )
    a = _wallet(session, _addr("a"), label="A")
    session.commit()
    flt = WalletTransactionFilter(asset="USDT_BASE", chain_id=CHAIN_POLYGON)

    with pytest.raises(DomainError) as excinfo:
        _service(session, settings).wallet_transactions(a.id, flt)

    assert excinfo.value.code == "FILTRO_INCOMPATIBLE"


def test_valor_eur_de_stablecoin_con_tipo_configurable(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """USDT_BASE se valora en EUR con el tipo EUR/USD de la fuente configurada."""
    session.add(
        CatalogToken(
            chain_id=CHAIN_BASE,
            contract_address=_contrato("USDT_BASE"),
            symbol="USDT",
            decimals=6,
            asset_code="USDT_BASE",
            activo=True,
        )
    )
    a = _wallet(session, _addr("a"), label="A")
    _tx(
        session,
        a,
        code="USDT_BASE",
        direction="incoming",
        amount="12.5",
        frm=_addr("x"),
        to=_addr("a"),
    )
    session.commit()

    monkeypatch.setattr(
        FrankfurterFxClient,
        "get_rate",
        lambda self, *args, **kwargs: {
            "date": date(2026, 6, 10),
            "base": "EUR",
            "quote": "USD",
            "rate": Decimal("1.25"),
            "source": "manual",
            "provider": "manual",
            "cached": True,
        },
    )
    resumen = _service(session, settings).wallet_summary(a.id)
    movimientos = _service(session, settings).wallet_transactions(a.id)

    assert "usd_value" not in movimientos[0]
    assert resumen["eur_rate"]["source"] == "manual"
    assert resumen["eur_total"] == Decimal("10.000000")
    activo = next(
        x for n in resumen["by_network"] for x in n["assets"] if x["asset"] == "USDT_BASE"
    )
    assert activo["eur_value"] == Decimal("10.000000")


def test_sin_tipo_de_cambio_los_saldos_no_se_valoran(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sin fuente de tipos disponible, no se inventa ningún valor en EUR."""
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="6", frm=_addr("x"), to=_addr("a"))
    session.commit()

    def sin_tipo(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise ExternalError("sin red")

    monkeypatch.setattr(FrankfurterFxClient, "get_rate", sin_tipo)
    resumen = _service(session, settings).wallet_summary(a.id)

    assert resumen["eur_rate"] is None
    assert resumen["eur_total"] is None
    activo = next(
        x for n in resumen["by_network"] for x in n["assets"] if x["asset"] == "USDC_BASE"
    )
    assert activo["eur_value"] is None


def test_volumen_por_periodo_sin_ganancia(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="4", frm=_addr("x"), to=_addr("a"), day=2)
    _tx(session, a, direction="outgoing", amount="1", to=_addr("z"), frm=_addr("a"), day=4)
    _tx(
        session,
        a,
        code="ETH_BASE",
        direction="incoming",
        amount="3",
        frm=_addr("x"),
        to=_addr("a"),
        day=2,
    )
    session.commit()
    service = _service(session, settings)

    def _filas(period: str) -> list[tuple[Any, ...]]:
        return [
            (r["period_start"], r["asset"], r["entradas"], r["salidas"], r["neto"])
            for r in service.wallet_volume(a.id, period)  # type: ignore[arg-type]
        ]

    # 2 y 4 de marzo de 2026 caen en la misma semana ISO (lunes 2); periodos más nuevos primero.
    assert _filas("day") == [
        (date(2026, 3, 4), "USDC_BASE", Decimal("0"), Decimal("1"), Decimal("-1")),
        (date(2026, 3, 2), "ETH_BASE", Decimal("3"), Decimal("0"), Decimal("3")),
        (date(2026, 3, 2), "USDC_BASE", Decimal("4"), Decimal("0"), Decimal("4")),
    ]
    assert _filas("week") == [
        (date(2026, 3, 2), "ETH_BASE", Decimal("3"), Decimal("0"), Decimal("3")),
        (date(2026, 3, 2), "USDC_BASE", Decimal("4"), Decimal("1"), Decimal("3")),
    ]
    assert _filas("month") == [
        (date(2026, 3, 1), "ETH_BASE", Decimal("3"), Decimal("0"), Decimal("3")),
        (date(2026, 3, 1), "USDC_BASE", Decimal("4"), Decimal("1"), Decimal("3")),
    ]
    assert _filas("year") == [
        (date(2026, 1, 1), "ETH_BASE", Decimal("3"), Decimal("0"), Decimal("3")),
        (date(2026, 1, 1), "USDC_BASE", Decimal("4"), Decimal("1"), Decimal("3")),
    ]
    assert all(
        set(r) == {"period_start", "asset", "entradas", "salidas", "neto"}
        for r in service.wallet_volume(a.id, "month")
    )


def test_actividad_y_ultima_sincronizacion_por_red(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _red(session, a, CHAIN_POLYGON)
    _tx(session, a, direction="incoming", amount="1", frm=_addr("x"), to=_addr("a"), day=1)
    _tx(session, a, direction="incoming", amount="2", frm=_addr("x"), to=_addr("a"), day=5)
    session.add_all(
        [
            # Las filas heredadas wallet:<id>:<chain> no gobiernan la vista.
            SyncHistory(
                source_type="blockchain",
                target=wallet_sync_target(a.id, CHAIN_BASE),
                status="failed",
                error_summary="Fallo heredado",
                finished_at=datetime(2026, 3, 8, tzinfo=UTC),
            ),
            SyncHistory(
                source_type="blockchain",
                target="base",
                status="completed",
                end_block=500,
                finished_at=datetime(2026, 3, 1, tzinfo=UTC),
            ),
            SyncHistory(
                source_type="blockchain",
                target="base",
                status="failed",
                error_summary="Fallo de red",
                finished_at=datetime(2026, 3, 2, tzinfo=UTC),
            ),
        ]
    )
    session.commit()

    summary = _service(session, settings).wallet_summary(a.id)

    assert summary["activity"] == {
        "first": settings.display_dt(datetime(2026, 3, 1, 12, tzinfo=UTC)),
        "last": settings.display_dt(datetime(2026, 3, 5, 12, tzinfo=UTC)),
    }
    syncs = {s["network"]: s for s in summary["last_syncs"]}
    assert syncs["base"]["status"] == "failed"
    assert syncs["base"]["error_summary"] == "Fallo de red"
    assert syncs["base"]["end_block"] is None
    assert syncs["base"]["finished_at"] == settings.display_dt(datetime(2026, 3, 2, tzinfo=UTC))
    assert syncs["polygon"]["status"] == "not_run"
    assert syncs["polygon"]["finished_at"] is None


def test_sin_sincronizacion_devuelve_not_run(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sin_rpc(monkeypatch)
    p = _wallet(session, _addr("p"), label="Polygon", chain_id=CHAIN_POLYGON)
    _tx(
        session,
        p,
        code="USDC_POLYGON",
        chain_id=CHAIN_POLYGON,
        direction="incoming",
        amount="1",
        frm=_addr("x"),
        to=_addr("p"),
    )
    session.commit()

    summary = _service(session, settings).wallet_summary(p.id)

    (sync,) = summary["last_syncs"]
    assert sync["status"] == "not_run"
    assert sync["finished_at"] is None
    assert sync["end_block"] is None


def test_resumen_no_incluye_estadisticas_retiradas(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _wallet(session, _addr("b"), label="B")
    _tx(session, a, direction="incoming", amount="4", frm=_addr("x"), to=_addr("a"))
    _tx(session, a, direction="outgoing", amount="1", to=_addr("b"), frm=_addr("a"))
    _tx(session, a, direction="outgoing", amount="2", to=_addr("z"), frm=_addr("a"))
    _tx(
        session,
        a,
        direction="incoming",
        amount="3",
        frm=_addr("y"),
        to=_addr("a"),
        operation_id=None,
    )
    session.commit()
    service = _service(session, settings)

    summary = service.wallet_summary(a.id)
    assert set(summary) == {
        "wallet",
        "has_movements",
        "transaction_count",
        "eur_total",
        "eur_rate",
        "activity",
        "by_network",
        "last_syncs",
    }
    assert {"counterparties", "largest_movements", "internal_transfers"}.isdisjoint(summary)
    assert "unlinked_count" not in summary
    assert "kind" in service.wallet_transactions(a.id)[0]
    texto = render_wallet_summary(summary)
    for retirado in (
        "Contrapartes",
        "Movimiento de mayor importe",
        "Transferencias internas",
        "sin vincular",
    ):
        assert retirado not in texto


def test_cartera_sin_movimientos_devuelve_aviso_sin_cifras(
    session: Session, settings: Settings
) -> None:
    vacia = _wallet(session, _addr("d"), label="Vacía")
    session.commit()
    service = _service(session, settings)

    summary = service.wallet_summary(vacia.id)

    assert summary["has_movements"] is False
    assert summary["transaction_count"] == 0
    assert summary["eur_total"] is None
    assert summary["activity"] == {"first": None, "last": None}
    assert all(red["assets"] == [] for red in summary["by_network"])
    assert service.wallet_transactions(vacia.id) == []
    assert service.wallet_volume(vacia.id, "month") == []
    assert summary["last_syncs"] == [
        {
            "network": "base",
            "chain_id": CHAIN_BASE,
            "status": "not_run",
            "end_block": None,
            "finished_at": None,
            "error_summary": None,
        }
    ]

    texto = render_wallet_summary(summary)
    assert "no tiene movimientos confirmados" in texto
    assert "Transacciones confirmadas: 0" in texto
    assert "Saldos por red y moneda" not in texto


def test_cartera_no_valida_lanza_not_found(session: Session, settings: Settings) -> None:
    ajena = _wallet(session, _addr("f"), label="Ajena", own=False)
    session.commit()
    service = _service(session, settings)

    for llamada in (
        lambda: service.wallet_summary(999_999),
        lambda: service.wallet_transactions(999_999),
        lambda: service.wallet_volume(999_999, "month"),
        lambda: service.sync_wallet(999_999),
        lambda: service.wallet_summary(ajena.id),
        lambda: service.wallet_transactions(ajena.id),
        lambda: service.wallet_volume(ajena.id, "month"),
        lambda: service.sync_wallet(ajena.id),
    ):
        with pytest.raises(NotFoundError) as excinfo:
            llamada()
        assert "0x" not in str(excinfo.value)

    with pytest.raises(NotFoundError) as inexistente:
        service.wallet_summary(999_999)
    assert str(inexistente.value) == "Cartera 999999 no encontrada"
    with pytest.raises(NotFoundError) as no_propia:
        service.wallet_summary(ajena.id)
    assert ajena.address not in str(no_propia.value)


def test_red_no_asociada_a_la_cartera_lanza_dominio(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _sin_rpc(monkeypatch)
    a = _wallet(session, _addr("a"), label="A")
    session.commit()

    with pytest.raises(DomainError) as excinfo:
        _service(session, settings).sync_wallet(a.id, chain_id=CHAIN_POLYGON)

    assert excinfo.value.code == "RED_NO_VALIDA_PARA_CARTERA"


def test_sincronizar_todas_las_redes_sigue_a_fallo_de_una_red(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _red(session, a, CHAIN_ETH)
    session.commit()
    monkeypatch.setattr(
        rpc_module, "RpcClient", lambda **_kw: FakeRpc(latest=50, max_block_range=100)
    )

    resultados = {
        r["chain_id"]: r for r in WalletService(session, _cfg(settings)).sync_wallet(a.id)
    }

    assert resultados[CHAIN_BASE]["status"] == "completed"
    assert resultados[CHAIN_ETH]["status"] == "failed"
    assert resultados[CHAIN_ETH]["error_summary"]
    assert "https://" not in resultados[CHAIN_ETH]["error_summary"]


def test_movimiento_sin_direcciones_no_rompe_el_calculo(
    session: Session, settings: Settings
) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="4", frm=None, to=None)
    _tx(session, a, direction="outgoing", amount="1", to=None, frm=None)
    session.commit()
    service = _service(session, settings)

    summary = service.wallet_summary(a.id)

    usdc = _por_moneda(_por_red(summary)[CHAIN_BASE])["USDC_BASE"]
    assert usdc["entradas"] == Decimal("4")
    assert usdc["salidas"] == Decimal("1")
    assert summary["transaction_count"] == 2
    assert service.wallet_transactions(a.id, WalletTransactionFilter(counterparty=_addr("a"))) == []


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
    service = _service(session, settings)

    summary = service.wallet_summary(a.id)

    usdc = _por_moneda(_por_red(summary)[CHAIN_BASE])["USDC_BASE"]
    assert usdc["entradas"] == Decimal("5")
    assert usdc["saldo"] == Decimal("5")
    assert len(service.wallet_transactions(a.id)) == 1
    assert service.wallet_volume(a.id, "year")[0]["entradas"] == Decimal("5")


def test_autotransferencia_no_cambia_saldo(session: Session, settings: Settings) -> None:
    a = _wallet(session, _addr("a"), label="A")
    _tx(session, a, direction="incoming", amount="4", frm=_addr("x"), to=_addr("a"))
    _tx(session, a, direction="outgoing", amount="2", to=_addr("a"), frm=_addr("a"))
    session.commit()

    summary = _service(session, settings).wallet_summary(a.id)

    usdc = _por_moneda(_por_red(summary)[CHAIN_BASE])["USDC_BASE"]
    assert usdc["saldo"] == Decimal("4")
    assert usdc["entradas"] == Decimal("6")
    assert usdc["salidas"] == Decimal("2")
    assert summary["transaction_count"] == 2


_HASH_BASE = "0x" + "ab" * 32
_HASH_POLYGON = "0x" + "cd" * 32


def test_explorer_tx_url_solo_para_redes_y_hash_validos(session: Session) -> None:
    """RF-03: la URL sale del catálogo y solo para hash hexadecimal de 32 bytes."""
    assert (
        explorer_tx_url(session, CHAIN_BASE, _HASH_BASE) == f"https://basescan.org/tx/{_HASH_BASE}"
    )
    assert explorer_tx_url(session, CHAIN_POLYGON, _HASH_POLYGON) == (
        f"https://polygonscan.com/tx/{_HASH_POLYGON}"
    )
    assert explorer_tx_url(session, CHAIN_ETH, _HASH_BASE) is None
    assert explorer_tx_url(session, CHAIN_BASE, None) is None
    assert explorer_tx_url(session, CHAIN_BASE, '0x"><script>alert(1)</script>') is None


def test_lista_entrega_url_del_scanner_por_red(session: Session, settings: Settings) -> None:
    """RF-03: cada transacción lleva la URL de su red; una red sin scanner, ninguna."""
    a = _wallet(session, _addr("a"), label="A")
    _red(session, a, CHAIN_POLYGON)
    _tx(session, a, direction="incoming", amount="5", frm=_addr("x"), to=_addr("a"), day=1)
    _tx(
        session,
        a,
        code="USDC_POLYGON",
        chain_id=CHAIN_POLYGON,
        direction="incoming",
        amount="7",
        frm=_addr("x"),
        to=_addr("a"),
        day=2,
    )
    _tx(
        session,
        a,
        code="ETH_BASE",
        chain_id=CHAIN_ETH,
        direction="incoming",
        amount="1",
        frm=_addr("x"),
        to=_addr("a"),
        day=3,
    )
    session.commit()

    filas = WalletService(session, settings).wallet_transactions(a.id)

    assert len(filas) == 3
    for fila in filas:
        if fila["network"] == "base":
            assert fila["explorer_tx_url"] == f"https://basescan.org/tx/{fila['tx_hash']}"
        elif fila["network"] == "polygon":
            assert fila["explorer_tx_url"] == f"https://polygonscan.com/tx/{fila['tx_hash']}"
        else:
            assert fila["explorer_tx_url"] is None
