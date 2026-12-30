"""Sincronización de carteras por red compartida: reanudación, rebobinado, idempotencia,
servicio ``WalletService.sync_wallet``, filtro de carteras y botón del explorador.

Reutiliza ``FakeRpc`` y ``_transfer`` de ``test_blockchain_sync``: un RPC en memoria que filtra
logs por bloque, dirección y topics. No se consulta ninguna red real.
"""

from __future__ import annotations

import threading
from datetime import date
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from requests import HTTPError, Response
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_blockchain_sync import (
    BASE,
    BATCH_LOGS,
    CONTRACT_BY_CHAIN,
    EXTERNAL,
    NETWORK_BY_CHAIN,
    SECRET_URL,
    START,
    WALLET_A,
    WALLET_B,
    FakeRpc,
    _CancelaAlLeer,
    _cfg,
    _transfer,
)
from web3.exceptions import Web3RPCError

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain import sync as sync_module
from crypto_manager.blockchain.rpc import RetryPolicy, RpcClient, _is_retryable
from crypto_manager.blockchain.sync import (
    SyncResult,
    _resume_block,
    ensure_chain_token,
    wallet_sync_target,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    BlockchainTransaction,
    CatalogNetwork,
    SyncHistory,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.operations.errors import DomainError, NotFoundError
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
    if chain_id in NETWORK_BY_CHAIN:
        contract = CONTRACT_BY_CHAIN[chain_id]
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


def _patch_rpc(monkeypatch: pytest.MonkeyPatch, fake: FakeRpc) -> None:
    monkeypatch.setattr(rpc_module, "RpcClient", lambda **_kwargs: fake)


# --- Punto de control compartido y rebobinado ----------------------------------------------


def test_wallet_sync_target_formato_heredado() -> None:
    """El target ``wallet:<id>:<chain>`` se conserva solo para filas históricas."""
    assert wallet_sync_target(7, BASE) == "wallet:7:8453"


def test_reset_invalida_start_block_y_reanudacion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Tras rebobinar, la sincronización vuelve a resolver la fecha y lee desde el inicio."""
    a, _ = _setup_wallets(session)
    cfg = _cfg(settings)
    rpc = FakeRpc([_transfer(EXTERNAL, WALLET_A, 1_000_000, block=50)], latest=100)
    _patch_rpc(monkeypatch, rpc)
    service = WalletService(session, cfg)

    first = service.sync_wallet(a.id)
    assert first[0]["status"] == "completed"
    assert _resume_block(session, "base") == 100
    assert len(_rows(session)) == 1

    # Se rebobina a 2026-01-01: el bloque 0 del RPC falso tiene medianoche de esa fecha.
    reset = service.reset_chain_sync(BASE, start_date=date(2026, 1, 1))
    assert reset == {
        "chain_id": BASE,
        "network": "base",
        "status": "reset",
        "start_date": "2026-01-01",
    }

    second = service.sync_wallet(a.id)
    assert second[0]["status"] == "completed"
    assert second[0]["start_block"] == 0
    assert min(rpc.get_logs_calls) == 0
    assert len(_rows(session)) == 1  # el evento del bloque 50 ya existía, no se duplica
    assert _history(session)[-2].checkpoint["reset"] is True
    assert _history(session)[-1].checkpoint["last_completed_block"] == 100


def test_reset_permite_fecha_anterior_y_resuelve_bloque_inicial(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un reset a una fecha más antigua resuelve un start_block menor sin borrar eventos."""
    a, _ = _setup_wallets(session)
    cfg = _cfg(settings)
    rpc = FakeRpc([_transfer(EXTERNAL, WALLET_A, 1_000_000, block=50)], latest=100)
    _patch_rpc(monkeypatch, rpc)
    service = WalletService(session, cfg)
    service.sync_wallet(a.id)

    # Un bloque con timestamp de 2025-12-31 (offline, sin RPC) queda resuelto en la fecha antigua.
    class EarlierRpc(FakeRpc):
        def block_timestamp(self, number: int) -> int:
            return super().block_timestamp(number) - 86_400

    earlier = EarlierRpc([_transfer(EXTERNAL, WALLET_A, 3_000_000, block=5)], latest=100)
    _patch_rpc(monkeypatch, earlier)
    service.reset_chain_sync(BASE, start_date=date(2025, 12, 31))
    result = service.sync_wallet(a.id)

    assert result[0]["start_block"] == 0
    assert min(earlier.get_logs_calls) == 0
    assert len(_rows(session)) == 2
    assert {r.amount for r in _rows(session)} == {Decimal("1"), Decimal("3")}


def test_ejecuciones_running_huerfanas_se_cierran_y_se_reanuda(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Una celda interrumpida deja ``running``; la siguiente ejecución la cierra y reanuda."""
    a, _ = _setup_wallets(session)
    session.add(
        SyncHistory(
            source_type="blockchain",
            provider="json-rpc",
            target="base",
            start_block=48,
            status="running",
            checkpoint={"start_date": START.isoformat(), "last_completed_block": 60},
        )
    )
    session.commit()
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
        _transfer(EXTERNAL, WALLET_A, 2_000_000, block=65),
    ]
    healthy = FakeRpc(logs, latest=100, max_block_range=10)
    _patch_rpc(monkeypatch, healthy)

    result = WalletService(session, _cfg(settings)).sync_wallet(a.id)

    assert result[0]["status"] == "completed"
    assert min(healthy.get_logs_calls) == 61
    assert [(r.amount, r.block_number) for r in _rows(session)] == [(Decimal("2"), 65)]
    assert _history(session)[0].status == "failed"
    assert _history(session)[0].checkpoint["last_completed_block"] == 60


# --- WalletService.sync_wallet (unificado con sync_chain) -----------------------------------


def test_wallet_service_cartera_no_valida_lanza_not_found(
    settings: Settings, session: Session
) -> None:
    """Identificador inexistente o cartera no propia; el mensaje no lleva direcciones."""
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
    assert data["start_block"] == 48
    assert data["end_block"] == 100
    assert data["records_inserted"] == 1
    assert data["error_summary"] is None
    assert SECRET_URL not in str(data)
    assert [row.target for row in _history(session)] == ["base"]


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
    """CB-10: URL RPC vacía en el catálogo: DomainError con el mensaje acordado, sin valor."""
    a, _ = _setup_wallets(session)
    red = session.scalar(select(CatalogNetwork).where(CatalogNetwork.chain_id == BASE))
    assert red is not None
    red.rpc_url = ""
    session.commit()
    cfg = _cfg(settings)

    (data,) = WalletService(session, cfg).sync_wallet(a.id)

    assert data["status"] == "failed"
    assert data["error_summary"] == "RPC no configurado para la red"
    assert "https://" not in data["error_summary"]
    assert _history(session) == []


def test_wallet_service_fallo_rpc_devuelve_causa_saneada(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un fallo del RPC no es excepción: vuelve como failed con la causa, sin URL ni secreto."""

    class ForbiddenRpc(FakeRpc):
        def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
            response = Response()
            response.status_code = 403
            response.url = SECRET_URL
            raise HTTPError("403 Client Error: Forbidden", response=response)

    a, _ = _setup_wallets(session)
    _patch_rpc(monkeypatch, ForbiddenRpc(latest=100, max_block_range=10))

    (data,) = WalletService(session, _cfg(settings)).sync_wallet(a.id)

    assert data["status"] == "failed"
    assert data["error_summary"] is not None
    assert data["error_summary"].startswith("HTTPError: 403")
    assert SECRET_URL not in data["error_summary"]
    assert "https://" not in data["error_summary"]


def test_wallet_service_fallo_tras_reintentos_incluye_causa(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El error final conserva el motivo del RPC, saneado y sin el endpoint."""
    a, _ = _setup_wallets(session)
    failing = FakeRpc(latest=100, max_block_range=10, fail_from=0)
    _patch_rpc(monkeypatch, failing)

    (data,) = WalletService(session, _cfg(settings)).sync_wallet(a.id)

    assert data["status"] == "failed"
    assert data["error_summary"] is not None
    assert "Fallo RPC tras 4 intentos" in data["error_summary"]
    assert "SECRETKEY" not in data["error_summary"]
    assert "https://" not in data["error_summary"]
    assert _history(session)[-1].status == "failed"


def test_rpc_client_conserva_la_causa_al_agotar_reintentos() -> None:
    """El mensaje final de RpcClient incluye el motivo, sin endpoint ni credenciales."""

    class FallingEth:
        @property
        def chain_id(self) -> int:
            raise TimeoutError(f"timeout en {SECRET_URL} token=secreto-123")

    class FallingWeb3:
        eth = FallingEth()

    rpc = RpcClient(
        network=NETWORK_BY_CHAIN[BASE],
        rpc_url=SECRET_URL,
        retry_policy=RetryPolicy(max_attempts=1),
    )
    rpc._w3 = FallingWeb3()

    with pytest.raises(RuntimeError) as info:
        rpc.chain_id()

    message = str(info.value)
    assert "Fallo RPC tras 1 intentos" in message
    assert "timeout" in message
    assert "secreto-123" not in message
    assert SECRET_URL not in message


def test_is_retryable_no_reintenta_errores_deterministas() -> None:
    """Un 403 o un límite de resultados no se reintenta; un 429 o timeout sí."""
    forbidden = Response()
    forbidden.status_code = 403
    throttled = Response()
    throttled.status_code = 429
    assert _is_retryable(HTTPError("403", response=forbidden)) is False
    assert _is_retryable(HTTPError("429", response=throttled)) is True
    assert (
        _is_retryable(
            Web3RPCError({"code": -32005, "message": "query returned more than 1000 results"})
        )
        is False
    )
    assert (
        _is_retryable(
            Web3RPCError(
                {"code": 4444, "message": "pruned history unavailable: earliest available 56500000"}
            )
        )
        is False
    )
    assert _is_retryable(TimeoutError("tiempo agotado")) is True


def test_wallet_service_red_no_pertenece_a_la_cartera(settings: Settings, session: Session) -> None:
    """Con chain_id de otra red, la validación devuelve RED_NO_VALIDA_PARA_CARTERA."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()

    with pytest.raises(DomainError) as info:
        WalletService(session, _cfg(settings)).sync_wallet(a.id, chain_id=CHAIN_ETH)
    assert info.value.code == "RED_NO_VALIDA_PARA_CARTERA"


def test_saldo_sin_entradas_previas_es_cero_en_resumen(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Con historial completo desde el inicio, el saldo de la cartera nunca baja de cero."""
    a, _ = _setup_wallets(session)
    logs = [
        _transfer(EXTERNAL, WALLET_A, 2_000_000, block=60),
        _transfer(WALLET_A, EXTERNAL, 1_500_000, block=62),
        _transfer(WALLET_A, EXTERNAL, 500_000, block=64),
    ]
    _patch_rpc(monkeypatch, FakeRpc(logs, latest=100))
    service = WalletService(session, _cfg(settings))
    service.sync_wallet(a.id)

    summary = service.wallet_summary(a.id)
    usdc = next(x for x in summary["by_network"][0]["assets"] if x["asset"] == "USDC_BASE")
    assert usdc["saldo"] == Decimal("0")
    assert AccountingService(session)._asset_balances()["USDC_BASE"][BASE] == Decimal("0")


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
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[dict[str, Any]]:
        llamadas.append(wallet_id)
        return [
            {
                "wallet_id": wallet_id,
                "chain_id": BASE,
                "network": "base",
                "status": "completed",
                "start_block": 48,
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

    def _falla(
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> None:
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
        self: WalletService,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Any = None,
        cancel_event: Any = None,
    ) -> list[dict[str, Any]]:
        estado_durante.append(boton.disabled)
        return [
            {
                "wallet_id": wallet_id,
                "chain_id": BASE,
                "network": "base",
                "status": "completed",
                "start_block": 48,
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
    assert consultadas == [(CHAIN_POLYGON, "https://polygon.drpc.org")]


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


# --- Progreso y cancelación cooperativa en el servicio ---------------------------------------


def test_sync_chain_del_servicio_reenvia_progreso_y_cancelacion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WalletService.sync_chain reenvía progress y cancel_event a la sincronización de red."""
    _patch_rpc(monkeypatch, FakeRpc(latest=50, max_block_range=100))
    capturado: dict[str, Any] = {}
    snapshots: list[dict[str, Any]] = []

    def progress(snapshot: dict[str, Any]) -> None:
        snapshots.append(snapshot)

    def falsa(sesion: Session, cfg: Any, rpc: Any, network: Any, **kwargs: Any) -> SyncResult:
        capturado.update(kwargs)
        return SyncResult(status="completed", start_block=0, end_block=50)

    monkeypatch.setattr(sync_module, "sync_chain", falsa)
    cancel = threading.Event()

    data = WalletService(session, _cfg(settings)).sync_chain(
        BASE, progress=progress, cancel_event=cancel
    )

    assert data["status"] == "completed"
    assert capturado["progress"] is progress
    assert capturado["cancel_event"] is cancel
    assert capturado["on_batch_committed"] == session.commit
    assert snapshots == []  # la red real es el falso: el servicio no inventa snapshots


def test_sync_wallet_aneade_posicion_de_red_al_snapshot(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-02: cada snapshot llega con network_position y networks_total del recorrido."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()
    _patch_rpc(monkeypatch, FakeRpc(latest=50, max_block_range=100))
    snapshots: list[dict[str, Any]] = []

    def falsa(sesion: Session, cfg: Any, rpc: Any, network: Any, **kwargs: Any) -> SyncResult:
        callback = kwargs["progress"]
        assert callback is not None
        callback(
            {
                "chain_id": network.chain_id,
                "network": network.name,
                "last_completed_block": None,
                "target_block": 50,
                "batch_size": 10,
            }
        )
        return SyncResult(status="completed", start_block=0, end_block=50)

    monkeypatch.setattr(sync_module, "sync_chain", falsa)

    WalletService(session, _cfg(settings)).sync_wallet(a.id, progress=snapshots.append)

    assert snapshots == [
        {
            "chain_id": CHAIN_POLYGON,
            "network": "polygon",
            "last_completed_block": None,
            "target_block": 50,
            "batch_size": 10,
            "network_position": 1,
            "networks_total": 2,
        },
        {
            "chain_id": BASE,
            "network": "base",
            "last_completed_block": None,
            "target_block": 50,
            "batch_size": 10,
            "network_position": 2,
            "networks_total": 2,
        },
    ]


def test_cancelar_entre_redes_deja_las_pendientes_como_not_run(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7: la segunda red no se inicia; sale not_run sin consultar su RPC."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()
    cancel = threading.Event()
    iniciadas: list[int] = []

    def _cliente(**kwargs: Any) -> FakeRpc:
        iniciadas.append(kwargs["network"].chain_id)
        return FakeRpc(latest=50, max_block_range=100)

    monkeypatch.setattr(rpc_module, "RpcClient", _cliente)

    def falsa(sesion: Session, cfg: Any, rpc: Any, network: Any, **kwargs: Any) -> SyncResult:
        cancel.set()  # la primera red termina cancelada; la siguiente no debe iniciarse
        return SyncResult(status="cancelled", start_block=0, end_block=20, records_inserted=1)

    monkeypatch.setattr(sync_module, "sync_chain", falsa)

    resultados = WalletService(session, _cfg(settings)).sync_wallet(a.id, cancel_event=cancel)

    assert [r["chain_id"] for r in resultados] == [CHAIN_POLYGON, BASE]
    assert [r["status"] for r in resultados] == ["cancelled", "not_run"]
    assert iniciadas == [CHAIN_POLYGON]
    pendiente = resultados[1]
    assert pendiente["wallet_id"] == a.id
    assert pendiente["network"] == "base"
    assert pendiente["start_block"] is None
    assert pendiente["end_block"] is None
    assert pendiente["records_inserted"] == 0
    assert pendiente["records_skipped"] == 0
    assert pendiente["error_summary"] is None


def test_cancelar_antes_de_empezar_deja_todas_las_redes_not_run(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-03: con el evento activo desde el inicio no se construye ningún cliente RPC."""
    a = _wallet(session, WALLET_A, chain_id=CHAIN_POLYGON)
    session.add(WalletNetwork(wallet_id=a.id, chain_id=BASE))
    session.flush()
    cancel = threading.Event()
    cancel.set()
    iniciadas: list[int] = []

    def _cliente(**kwargs: Any) -> FakeRpc:
        iniciadas.append(kwargs["network"].chain_id)
        return FakeRpc(latest=50, max_block_range=100)

    monkeypatch.setattr(rpc_module, "RpcClient", _cliente)

    def falsa(*args: Any, **kwargs: Any) -> SyncResult:  # pragma: no cover - no debe llamarse
        raise AssertionError("no se sincroniza ninguna red con el evento activo")

    monkeypatch.setattr(sync_module, "sync_chain", falsa)

    resultados = WalletService(session, _cfg(settings)).sync_wallet(a.id, cancel_event=cancel)

    assert [r["status"] for r in resultados] == ["not_run", "not_run"]
    assert iniciadas == []
    assert _history(session) == []


def test_cancelada_por_el_servicio_reanuda_desde_el_checkpoint(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-05 y escenario 4: tras cancelar, la siguiente sincronización arranca en el checkpoint."""
    a, _ = _setup_wallets(session)
    cfg = _cfg(settings)
    cancel = threading.Event()
    rpc = _CancelaAlLeer(BATCH_LOGS, cancel=cancel, cancel_from=58)
    _patch_rpc(monkeypatch, rpc)

    (primera,) = WalletService(session, cfg).sync_wallet(a.id, cancel_event=cancel)

    assert primera["status"] == "cancelled"
    assert primera["end_block"] == 67
    assert primera["records_inserted"] == 2  # bloques 50 (A) y 60 (B)
    assert _history(session)[-1].status == "cancelled"
    assert _history(session)[-1].checkpoint == {
        "start_date": START.isoformat(),
        "last_completed_block": 67,
    }
    assert _history(session)[-1].finished_at is not None

    sano = FakeRpc(BATCH_LOGS, latest=100)
    _patch_rpc(monkeypatch, sano)
    (segunda,) = WalletService(session, cfg).sync_wallet(a.id)

    assert segunda["status"] == "completed"
    assert min(sano.get_logs_calls) == 68
    assert 48 not in sano.get_logs_calls
    assert segunda["records_inserted"] == 2  # bloques 70 (A) y 95 (B)
    assert len(_rows(session)) == 4
