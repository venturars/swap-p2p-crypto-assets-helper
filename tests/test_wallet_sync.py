"""Sincronización por cartera: lectura desde el bloque 0, reanudación propia, idempotencia,
servicio ``WalletService.sync_wallet``, filtro del tablero y botón del explorador.

Reutiliza ``FakeRpc`` y ``_transfer`` de ``test_blockchain_sync``: un RPC en memoria que filtra
logs por bloque, dirección y topics. No se consulta ninguna red real.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_blockchain_sync import (
    BASE,
    EXTERNAL,
    SECRET_URL,
    WALLET_A,
    WALLET_B,
    FakeRpc,
    _cfg,
    _transfer,
)
from web3.exceptions import Web3RPCError

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.networks import NETWORKS, contracts_for_chain
from crypto_manager.blockchain.sync import (
    _resume_block,
    ensure_chain_token,
    sync_chain,
    sync_wallet,
    wallet_sync_target,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    BlockchainTransaction,
    SyncHistory,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.operations.errors import NotFoundError
from crypto_manager.operations.service import AccountingService, WalletService
from crypto_manager.ui.wallet_explorer import (
    build_wallet_explorer,
    render_error,
    render_sync_result,
)

CHAIN_ETH = 1
CHAIN_POLYGON = 137


def _wallet(session: Session, address: str, *, chain_id: int = BASE, own: bool = True) -> Wallet:
    """Cartera con su red y, si la red tiene USDC verificado, el token que sigue."""
    wallet = Wallet(
        alias="Cartera",
        address=address.lower(),
        display_address=address[:6] + "…" + address[-4:],
        is_active=own,
    )
    session.add(wallet)
    session.flush()
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=chain_id))
    if chain_id in NETWORKS:
        contract = next(iter(contracts_for_chain(chain_id)))
        token = ensure_chain_token(session, chain_id, contract)
        session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
    session.flush()
    return wallet


def _rows(session: Session) -> list[BlockchainTransaction]:
    return list(session.scalars(select(BlockchainTransaction).order_by(BlockchainTransaction.id)))


def _history(session: Session) -> list[SyncHistory]:
    return list(session.scalars(select(SyncHistory).order_by(SyncHistory.id)))


def _setup_wallets(session: Session) -> tuple[Wallet, Wallet]:
    a = _wallet(session, WALLET_A)
    b = _wallet(session, WALLET_B)
    session.flush()
    return a, b


# --- wallet_sync_target y sync_wallet (blockchain) -----------------------------------------


def test_wallet_sync_target_formato() -> None:
    """El target de la cartera en una red es ``wallet:<id>:<chain_id>``."""
    assert wallet_sync_target(7, BASE) == "wallet:7:8453"


def test_sync_wallet_lee_desde_bloque_cero(settings: Settings, session: Session) -> None:
    """Escenario 9: envío en el bloque 10 e ingreso ajeno en el 5000; empieza en 0 y guarda ambos."""
    a, _ = _setup_wallets(session)
    logs = [
        _transfer(WALLET_A, EXTERNAL, 1_500_000, block=10),
        _transfer(EXTERNAL, WALLET_A, 2_000_000, block=5000),
    ]
    rpc = FakeRpc(logs, latest=6000, max_block_range=1000)

    result = sync_wallet(session, rpc, a, BASE)  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.start_block == 0
    assert result.end_block == 6000
    assert result.records_inserted == 2
    assert min(rpc.get_logs_calls) == 0
    rows = _rows(session)
    assert {row.direction for row in rows} == {"outgoing", "incoming"}
    assert all(row.wallet_id == a.id for row in rows)
    assert all(isinstance(row.amount, Decimal) for row in rows)
    assert {row.amount for row in rows} == {Decimal("1.5"), Decimal("2")}
    (row,) = _history(session)
    assert row.target == wallet_sync_target(a.id, BASE) == f"wallet:{a.id}:{BASE}"
    assert row.source_type == "blockchain"
    assert row.provider == "json-rpc"
    assert row.start_block == 0
    assert row.status == "completed"
    assert row.end_block == 6000


def test_sync_wallet_envio_interno_solo_en_origen(settings: Settings, session: Session) -> None:
    """Escenario 10: A envía 1,5 a B. B no guarda fila; A guarda una sola fila outgoing."""
    a, b = _setup_wallets(session)
    logs = [_transfer(WALLET_A, WALLET_B, 1_500_000, block=20)]

    sync_b = sync_wallet(session, FakeRpc(logs, latest=50, max_block_range=100), b, BASE)  # type: ignore[arg-type]
    assert sync_b.records_inserted == 0
    assert [r for r in _rows(session) if r.wallet_id == b.id] == []

    sync_a = sync_wallet(session, FakeRpc(logs, latest=50, max_block_range=100), a, BASE)  # type: ignore[arg-type]
    assert sync_a.records_inserted == 1
    (row,) = _rows(session)
    assert row.wallet_id == a.id
    assert row.direction == "outgoing"
    assert row.amount == Decimal("1.5")


def test_sync_wallet_saldos_de_origen_y_destino(settings: Settings, session: Session) -> None:
    """Escenario 10 con el resumen: A sale 1,5 y B lo recibe, con la misma cifra en ambos."""
    a, b = _setup_wallets(session)
    logs = [_transfer(WALLET_A, WALLET_B, 1_500_000, block=20)]
    sync_wallet(session, FakeRpc(logs, latest=50, max_block_range=100), b, BASE)  # type: ignore[arg-type]
    sync_wallet(session, FakeRpc(logs, latest=50, max_block_range=100), a, BASE)  # type: ignore[arg-type]

    service = WalletService(session, _cfg(settings))
    res_a = service.wallet_summary(a.id)
    res_b = service.wallet_summary(b.id)

    usdc_a = next(x for x in res_a["by_network"][0]["assets"] if x["asset"] == "USDC_BASE")
    usdc_b = next(x for x in res_b["by_network"][0]["assets"] if x["asset"] == "USDC_BASE")
    assert usdc_a["salidas"] == Decimal("1.5")
    assert usdc_a["saldo"] == Decimal("-1.5")
    assert usdc_b["entradas"] == Decimal("1.5")
    assert usdc_b["saldo"] == Decimal("1.5")
    salida = service.wallet_transactions(a.id)[0]
    entrada = service.wallet_transactions(b.id)[0]
    assert (salida["direction"], salida["kind"]) == ("enviada", "interna")
    assert (entrada["direction"], entrada["kind"]) == ("recibida", "interna")


def test_sync_wallet_repetir_no_duplica(settings: Settings, session: Session) -> None:
    """Escenario 11: repetir con la cartera al día inserta 0 y no cambia el número de filas."""
    a, _ = _setup_wallets(session)
    logs = [_transfer(EXTERNAL, WALLET_A, 1_000_000, block=60)]
    first = sync_wallet(session, FakeRpc(logs, latest=100, max_block_range=10), a, BASE)  # type: ignore[arg-type]
    assert first.records_inserted == 1

    second = sync_wallet(session, FakeRpc(logs, latest=100, max_block_range=10), a, BASE)  # type: ignore[arg-type]
    assert second.status == "completed"
    assert second.records_inserted == 0
    assert len(_rows(session)) == 1

    # Sin puntos de control, la misma ventana vuelve a leerse: la clave única evita duplicados.
    for row in _history(session):
        row.checkpoint = None
    session.flush()
    third = sync_wallet(session, FakeRpc(logs, latest=100, max_block_range=10), a, BASE)  # type: ignore[arg-type]
    assert third.records_inserted == 0
    assert third.records_skipped == 1
    assert len(_rows(session)) == 1


def test_sync_wallet_reanuda_desde_su_checkpoint(settings: Settings, session: Session) -> None:
    """Escenario 12: tras un fallo en el lote 60-69, la siguiente consulta empieza en 60."""
    a, _ = _setup_wallets(session)
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
        _transfer(EXTERNAL, WALLET_A, 3_000_000, block=62),
    ]
    failing = FakeRpc(logs, latest=100, max_block_range=10, fail_from=60)
    first = sync_wallet(session, failing, a, BASE)  # type: ignore[arg-type]
    assert first.status == "failed"
    assert first.end_block == 59

    healthy = FakeRpc(logs, latest=100, max_block_range=10)
    resumed = sync_wallet(session, healthy, a, BASE)  # type: ignore[arg-type]

    assert resumed.status == "completed"
    assert min(healthy.get_logs_calls) == 60
    assert 0 not in healthy.get_logs_calls
    assert resumed.records_inserted == 1
    assert len(_rows(session)) == 2


def test_sync_wallet_fallo_rpc_guarda_error_saneado(settings: Settings, session: Session) -> None:
    """Escenario 13: fallo tras un lote; error saneado sin URL, lotes confirmados conservados."""
    a, _ = _setup_wallets(session)
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
        _transfer(EXTERNAL, WALLET_A, 3_000_000, block=62),
    ]
    failing = FakeRpc(logs, latest=100, max_block_range=10, fail_from=60)

    result = sync_wallet(session, failing, a, BASE)  # type: ignore[arg-type]

    assert result.status == "failed"
    assert result.error_summary is not None
    assert result.error_summary.startswith("RuntimeError:")
    assert SECRET_URL not in result.error_summary
    assert "SECRETKEY" not in result.error_summary
    assert "https://" not in result.error_summary
    row = _history(session)[-1]
    assert row.status == "failed"
    assert row.error_summary == result.error_summary
    assert row.checkpoint["last_completed_block"] == 59
    assert len(_rows(session)) == 1


def test_sync_wallet_limite_no_menor_registra_fallo(settings: Settings, session: Session) -> None:
    """CB-12: si el proveedor anuncia un tope que no es menor que el configurado, es un fallo."""

    class CappedRpc(FakeRpc):
        def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
            raise Web3RPCError({"code": -32602, "message": "block range exceeds maximum 100"})

    a, _ = _setup_wallets(session)
    result = sync_wallet(session, CappedRpc(latest=100, max_block_range=100), a, BASE)  # type: ignore[arg-type]

    assert result.status == "failed"
    assert result.error_summary is not None
    assert _history(session)[-1].status == "failed"


def test_sync_wallet_rango_rechazado_reduce_el_lote(settings: Settings, session: Session) -> None:
    """CB-12: el proveedor rechaza el rango; el lote se reduce al tope anunciado y sigue."""

    class CappedRpc(FakeRpc):
        def get_logs(
            self,
            *,
            from_block: int,
            to_block: int,
            address: str | None = None,
            topics: list[Any] | None = None,
        ) -> list[dict[str, Any]]:
            if to_block - from_block + 1 > 20:
                raise Web3RPCError(
                    {
                        "code": -32602,
                        "message": "invalid argument 0: block range exceeds maximum 20",
                    }
                )
            return super().get_logs(
                from_block=from_block, to_block=to_block, address=address, topics=topics
            )

    a, _ = _setup_wallets(session)
    logs = [_transfer(EXTERNAL, WALLET_A, 1_000_000, block=50)]
    rpc = CappedRpc(logs, latest=100, max_block_range=100)

    result = sync_wallet(session, rpc, a, BASE)  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.records_inserted == 1
    assert rpc.max_block_range == 20
    assert min(rpc.get_logs_calls) == 0


def test_sync_wallet_sin_movimientos_no_inserta_filas(settings: Settings, session: Session) -> None:
    """CB-11: cartera sin movimientos termina completed con cero insertados."""
    a, _ = _setup_wallets(session)

    result = sync_wallet(session, FakeRpc(latest=30, max_block_range=100), a, BASE)  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.end_block == 30
    assert result.records_inserted == 0
    assert result.records_skipped == 0
    assert _rows(session) == []


def test_sync_wallet_no_altera_sincronizacion_de_red(settings: Settings, session: Session) -> None:
    """Escenario 14: el punto de control y el estado de la red no cambian tras sincronizar la cartera."""
    a, _ = _setup_wallets(session)
    cfg = _cfg(settings)
    sync_chain(session, cfg, FakeRpc(latest=80, max_block_range=100), BASE)  # type: ignore[arg-type]
    red_antes = _resume_block(session, "base")
    filas_red = [
        (row.target, row.status, row.checkpoint)
        for row in _history(session)
        if row.target == "base"
    ]

    sync_wallet(session, FakeRpc([_transfer(EXTERNAL, WALLET_A, 1, block=60)], latest=200), a, BASE)  # type: ignore[arg-type]

    assert _resume_block(session, "base") == red_antes
    assert [
        (row.target, row.status, row.checkpoint)
        for row in _history(session)
        if row.target == "base"
    ] == filas_red
    assert _resume_block(session, wallet_sync_target(a.id, BASE)) == 200


def test_dashboard_ignora_filas_de_cartera(settings: Settings, session: Session) -> None:
    """Escenario 14: una ejecución de cartera posterior no cambia el último estado del tablero."""
    a, _ = _setup_wallets(session)
    antes = datetime.now(UTC) - timedelta(hours=1)
    session.add(
        SyncHistory(
            source_type="blockchain",
            provider="json-rpc",
            target="base",
            start_block=48,
            status="completed",
            checkpoint={"start_date": "2026-01-02", "last_completed_block": 80},
            started_at=antes,
            finished_at=antes,
        )
    )
    session.flush()
    assert AccountingService(session).dashboard_summary()["last_sync_status"] == "completed"

    failing = FakeRpc(latest=100, max_block_range=10, fail_from=0)
    sync_wallet(session, failing, a, BASE)  # type: ignore[arg-type]

    assert _history(session)[-1].target == wallet_sync_target(a.id, BASE)
    assert AccountingService(session).dashboard_summary()["last_sync_status"] == "completed"


def test_sync_wallet_red_sin_tokens_no_llama_al_rpc(settings: Settings, session: Session) -> None:
    """CB-09: una red sin token seguido queda completed con cero registros y sin RPC."""
    wallet = _wallet(session, WALLET_A, chain_id=CHAIN_ETH)
    rpc = FakeRpc(latest=10)

    result = sync_wallet(session, rpc, wallet, CHAIN_ETH)  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.records_inserted == 0
    assert rpc.get_logs_calls == []


# --- WalletService.sync_wallet -------------------------------------------------------------


def _patch_rpc(monkeypatch: pytest.MonkeyPatch, fake: FakeRpc) -> None:
    monkeypatch.setattr(rpc_module, "RpcClient", lambda **_kwargs: fake)


def test_wallet_service_cartera_no_valida_lanza_not_found(
    settings: Settings, session: Session
) -> None:
    """Escenario 15: identificador inexistente o cartera no propia; el mensaje no lleva direcciones."""
    ajena = _wallet(session, WALLET_B, own=False)
    service = WalletService(session, _cfg(settings))

    with pytest.raises(NotFoundError) as inexistente:
        service.sync_wallet(999_999)
    assert str(inexistente.value) == "Cartera 999999 no encontrada"

    with pytest.raises(NotFoundError) as no_propia:
        service.sync_wallet(ajena.id)
    assert str(no_propia.value) == f"Cartera {ajena.id} no encontrada"
    assert WALLET_B not in str(no_propia.value)
    assert _history(session) == []


def test_wallet_service_sync_wallet_devuelve_resultado_saneado(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-18: el diccionario trae las claves acordadas y no muestra la URL RPC."""
    a, _ = _setup_wallets(session)
    _patch_rpc(
        monkeypatch, FakeRpc([_transfer(EXTERNAL, WALLET_A, 1_500_000, block=60)], latest=100)
    )

    data = WalletService(session, _cfg(settings)).sync_wallet(a.id)[0]

    assert set(data) == {
        "wallet_id",
        "chain_id",
        "network",
        "status",
        "start_block",
        "end_block",
        "records_inserted",
        "records_skipped",
        "error_summary",
    }
    assert data["wallet_id"] == a.id
    assert data["chain_id"] == BASE
    assert data["network"] == "base"
    assert data["status"] == "completed"
    assert data["start_block"] == 0
    assert data["end_block"] == 100
    assert data["records_inserted"] == 1
    assert data["error_summary"] is None
    assert SECRET_URL not in str(data)


def test_wallet_service_red_sin_soporte_queda_failed_sin_url(
    settings: Settings, session: Session
) -> None:
    """Una red sin soporte queda como ``failed`` en su entrada, con error saneado y sin URL."""
    wallet = _wallet(session, WALLET_A, chain_id=CHAIN_ETH)
    (data,) = WalletService(session, _cfg(settings)).sync_wallet(wallet.id)

    assert data["status"] == "failed"
    assert data["chain_id"] == CHAIN_ETH
    assert data["error_summary"] is not None
    assert "https://" not in data["error_summary"]
    assert SECRET_URL not in data["error_summary"]


def test_sync_wallet_sin_url_rpc_no_muestra_valor(settings: Settings, session: Session) -> None:
    """CB-10: URL RPC vacía para la red: DomainError con el mensaje acordado, sin valor."""
    a, _ = _setup_wallets(session)
    cfg = _cfg(settings, base_rpc_url="")

    (data,) = WalletService(session, cfg).sync_wallet(a.id)

    assert data["status"] == "failed"
    assert data["error_summary"] == "RPC no configurado para la red"
    assert "https://" not in data["error_summary"]
    assert _history(session) == []


def test_wallet_service_fallo_rpc_devuelve_failed(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fallo del RPC no es excepción: vuelve como status failed con error saneado."""
    a, _ = _setup_wallets(session)
    _patch_rpc(monkeypatch, FakeRpc(latest=100, fail_from=0, max_block_range=10))

    (data,) = WalletService(session, _cfg(settings)).sync_wallet(a.id)

    assert data["status"] == "failed"
    assert data["error_summary"] is not None
    assert SECRET_URL not in data["error_summary"]
    assert "https://" not in data["error_summary"]


# --- Presentación del explorador -----------------------------------------------------------


def test_render_sync_result_escapa_y_muestra_recuentos() -> None:
    """El resultado se escapa, muestra bloques y recuentos y abrevia direcciones del error."""
    texto = render_sync_result(
        [
            {
                "wallet_id": 1,
                "chain_id": BASE,
                "network": "<b>base</b>",
                "status": "failed",
                "start_block": 0,
                "end_block": None,
                "records_inserted": 3,
                "records_skipped": 1,
                "error_summary": "RuntimeError: fallo en " + WALLET_A,
            }
        ]
    )

    assert "<b>base</b>" not in texto
    assert "&lt;b&gt;base&lt;/b&gt;" in texto
    assert "fallida" in texto
    assert "Insertados: 3" in texto
    assert "Omitidos: 1" in texto
    assert WALLET_A not in texto
    assert "—" in texto


def test_render_error_nombra_la_accion_y_sanea() -> None:
    """render_error usa la acción pedida y no muestra el secreto."""
    texto = render_error(RuntimeError("token=clave-456 en " + WALLET_A), "sincronizar la cartera")

    assert "Error al sincronizar la cartera" in texto
    assert "clave-456" not in texto
    assert WALLET_A not in texto


def _explorador(session: Session, settings: Settings) -> widgets.VBox:
    a = _wallet(session, WALLET_A)
    a.alias = "Alfa"
    session.commit()
    session.close()
    return build_wallet_explorer(settings)


def _descendientes(widget: widgets.Widget) -> list[widgets.Widget]:
    """Todos los widgets de un árbol, en orden de aparición."""
    hijos = list(getattr(widget, "children", ()))
    return [w for h in hijos for w in [h, *_descendientes(h)]]


def _boton(widget: widgets.VBox, descripcion: str = "Sincronizar cartera") -> widgets.Button:
    return next(
        w
        for w in _descendientes(widget)
        if isinstance(w, widgets.Button) and w.description == descripcion
    )


def _vista_sincronizacion(widget: widgets.VBox) -> widgets.HTML:
    """Vista que sigue a la fila de controles: donde pinta el resultado de sincronizar."""
    hijos = list(widget.children)
    return hijos[next(i for i, c in enumerate(hijos) if isinstance(c, widgets.HBox)) + 1]


def _textos(widget: widgets.VBox) -> str:
    return " ".join(w.value for w in _descendientes(widget) if isinstance(w, widgets.HTML))


def _selector(widget: widgets.VBox) -> widgets.Dropdown:
    return next(w for w in _descendientes(widget) if isinstance(w, widgets.Dropdown))


def test_boton_sincroniza_la_cartera_seleccionada(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 16: el botón llama a sync_wallet con la cartera elegida y refresca la vista."""
    widget = _explorador(session, settings)
    llamadas: list[int] = []

    def _sync(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        llamadas.append(wallet_id)
        return [
            {
                "wallet_id": wallet_id,
                "chain_id": BASE,
                "network": "base",
                "status": "completed",
                "start_block": 0,
                "end_block": 100,
                "records_inserted": 2,
                "records_skipped": 0,
                "error_summary": None,
            }
        ]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    _boton(widget).click()

    assert len(llamadas) == 1
    assert llamadas[0] == _selector(widget).value
    assert "Sincronización completada" in _vista_sincronizacion(widget).value
    assert "Insertados: 2" in _vista_sincronizacion(widget).value
    assert "Alfa" in _textos(widget), "Tras sincronizar la vista debe refrescarse"


def test_boton_muestra_error_saneado(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 16: un error se muestra saneado y no deja la sincronización bloqueada."""
    widget = _explorador(session, settings)
    secreto = "api_key=clave-secreta-789"

    def _falla(self: WalletService, wallet_id: int, chain_id: int | None = None) -> None:
        raise RuntimeError(f"Fallo con {secreto} en {WALLET_A}")

    monkeypatch.setattr(WalletService, "sync_wallet", _falla)
    _boton(widget).click()

    texto = _vista_sincronizacion(widget).value
    assert "Error al sincronizar la cartera" in texto
    assert "clave-secreta-789" not in texto
    assert WALLET_A not in texto
    assert _boton(widget).disabled is False


def test_boton_queda_desactivado_mientras_sincroniza(
    session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-13: durante la sincronización el botón está desactivado; después vuelve a activarse."""
    widget = _explorador(session, settings)
    boton = _boton(widget)
    estado_durante: list[bool] = []

    def _sync(
        self: WalletService, wallet_id: int, chain_id: int | None = None
    ) -> list[dict[str, Any]]:
        estado_durante.append(boton.disabled)
        return [
            {
                "wallet_id": wallet_id,
                "chain_id": BASE,
                "network": "base",
                "status": "completed",
                "start_block": 0,
                "end_block": 1,
                "records_inserted": 0,
                "records_skipped": 0,
                "error_summary": None,
            }
        ]

    monkeypatch.setattr(WalletService, "sync_wallet", _sync)
    boton.click()

    assert estado_durante == [True]
    assert boton.disabled is False


# --- Sincronización por red desde el servicio -----------------------------------------------


def test_sync_wallet_con_red_consulta_solo_su_rpc(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-01: con chain_id solo se construye el cliente de esa red y se usa su RPC."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()
    consultadas: list[tuple[int, str]] = []

    def _cliente(**kwargs: Any) -> FakeRpc:
        consultadas.append((kwargs["network"].chain_id, kwargs["rpc_url"]))
        return FakeRpc(latest=50, max_block_range=100)

    monkeypatch.setattr(rpc_module, "RpcClient", _cliente)
    cfg = _cfg(settings)

    (data,) = WalletService(session, cfg).sync_wallet(a.id, chain_id=CHAIN_POLYGON)

    assert data["chain_id"] == CHAIN_POLYGON
    assert consultadas == [(CHAIN_POLYGON, cfg.polygon_rpc_url)]


def test_sync_wallet_todas_las_redes_consulta_cada_rpc(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-01: sin chain_id se consulta cada red de la cartera, una línea por red."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()
    consultadas: list[int] = []

    def _cliente(**kwargs: Any) -> FakeRpc:
        consultadas.append(kwargs["network"].chain_id)
        return FakeRpc(latest=50, max_block_range=100)

    monkeypatch.setattr(rpc_module, "RpcClient", _cliente)

    resultados = WalletService(session, _cfg(settings)).sync_wallet(a.id)

    assert consultadas == [CHAIN_POLYGON, BASE]
    assert [r["chain_id"] for r in resultados] == [CHAIN_POLYGON, BASE]
