"""Sincronización on-chain con un RPC en memoria: fecha, lotes, reanudación, errores y saldos."""

from __future__ import annotations

import re
import threading
from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.networks import NetworkConfig
from crypto_manager.blockchain.rpc import RpcClient
from crypto_manager.blockchain.sync import ensure_chain_token, sync_chain
from crypto_manager.blockchain.transfers import TRANSFER_TOPIC
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    CatalogNetwork,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.models.types import as_utc
from crypto_manager.operations.catalog import CatalogService
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.service import AccountingService, WalletService

BASE = 8453
POLYGON = 137
START = date(2026, 1, 2)  # medianoche UTC: bloque 48 si ts(n) = medianoche + n * 1800
# Espejo de la fila sembrada en el catálogo (conftest.seed_catalog).
NETWORK_BY_CHAIN = {
    BASE: NetworkConfig(
        chain_id=BASE,
        name="base",
        rpc_url="https://mainnet.base.org",
        explorer="https://basescan.org",
        sync_start_date=START,
    ),
    POLYGON: NetworkConfig(
        chain_id=POLYGON,
        name="polygon",
        rpc_url="https://polygon.drpc.org",
        explorer="https://polygonscan.com",
        sync_start_date=START,
    ),
}
CONTRACT_BY_CHAIN = {
    BASE: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
    POLYGON: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
}
CONTRACT, ASSET_CODE = CONTRACT_BY_CHAIN[BASE], "USDC_BASE"
WALLET_A = "0x1111111111111111111111111111111111111111"
WALLET_B = "0x3333333333333333333333333333333333333333"
EXTERNAL = "0x9999999999999999999999999999999999999999"
MIDNIGHT_2026_01_01 = int(datetime(2026, 1, 1, tzinfo=UTC).timestamp())
SECRET_URL = "https://rpc.example.test/v1/SECRETKEY"


class FakeRpc:
    """Doble de RpcClient: bloques con timestamp lineal y logs filtrados por topics."""

    def __init__(
        self,
        logs: list[dict[str, Any]] | None = None,
        *,
        latest: int = 100,
        offset: int = 0,
        max_block_range: int = 10,
        fail_from: int | None = None,
    ) -> None:
        self.logs = logs or []
        self.latest = latest
        self.offset = offset
        self.max_block_range = max_block_range
        self.fail_from = fail_from
        self.url = SECRET_URL
        self.get_logs_calls: list[int] = []

    def block_number(self) -> int:
        return self.latest

    def block_timestamp(self, number: int) -> int:
        if number < 0 or number > self.latest:
            raise ValueError(f"Bloque {number} no existe")
        return MIDNIGHT_2026_01_01 + self.offset + number * 1800

    def get_logs(
        self,
        *,
        from_block: int,
        to_block: int,
        address: str | None = None,
        topics: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        self.get_logs_calls.append(from_block)
        if self.fail_from is not None and from_block >= self.fail_from:
            raise RuntimeError(f"Fallo RPC tras 4 intentos en {self.url}")
        matched = []
        for log in self.logs:
            if not from_block <= log["blockNumber"] <= to_block:
                continue
            if address is not None and log["address"].lower() != address.lower():
                continue
            if topics is not None and not _topics_match(log["topics"], topics):
                continue
            matched.append(log)
        return matched


def _topics_match(log_topics: list[str], filter_topics: list[Any]) -> bool:
    for position, expected in enumerate(filter_topics):
        if expected is None:
            continue
        if position >= len(log_topics):
            return False
        options = expected if isinstance(expected, list) else [expected]
        if not any(log_topics[position].lower() == option.lower() for option in options):
            return False
    return True


def _topic_address(address: str) -> str:
    return "0x" + "0" * 24 + address.lower().removeprefix("0x")


def _transfer(
    from_addr: str, to_addr: str, raw: int, block: int, log_index: int = 0
) -> dict[str, Any]:
    tx_hash = "0x" + f"{block:x}{log_index:x}".zfill(64)
    return {
        "address": CONTRACT,
        "topics": [TRANSFER_TOPIC, _topic_address(from_addr), _topic_address(to_addr)],
        "data": "0x" + format(raw, "064x"),
        "blockNumber": block,
        "transactionHash": tx_hash,
        "logIndex": log_index,
    }


def _cfg(settings: Settings, **update: Any) -> Settings:
    return settings.model_copy(update=update)


def _network(chain_id: int, **update: Any) -> NetworkConfig:
    return replace(NETWORK_BY_CHAIN[chain_id], **update)


def _seed_wallets(session: Session) -> None:
    """Crea las carteras A y B activas en Base y Polygon, con su USDC seguido en cada red.

    Sustituye a la siembra desde la configuración: las pruebas declaran sus carteras.
    """
    for alias, address in (("Cartera A", WALLET_A), ("Cartera B", WALLET_B)):
        if session.scalars(select(Wallet).where(Wallet.address == address)).first():
            continue
        wallet = Wallet(alias=alias, address=address, display_address=address, is_active=True)
        wallet.networks = [WalletNetwork(chain_id=chain) for chain in (BASE, POLYGON)]
        session.add(wallet)
        session.flush()
        for chain in (BASE, POLYGON):
            contract = CONTRACT_BY_CHAIN[chain]
            token = ensure_chain_token(session, chain, contract)
            session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
    session.flush()


def _sync(
    session: Session,
    settings: Settings,
    rpc: Any,
    chain_id: int,
    *,
    network: NetworkConfig | None = None,
    **kwargs: Any,
) -> Any:
    """Declara las carteras de prueba y sincroniza la red."""
    _seed_wallets(session)
    return sync_chain(session, settings, rpc, network or NETWORK_BY_CHAIN[chain_id], **kwargs)


def _rows(session: Session) -> list[BlockchainTransaction]:
    return list(session.scalars(select(BlockchainTransaction).order_by(BlockchainTransaction.id)))


def _history(session: Session) -> list[SyncHistory]:
    return list(session.scalars(select(SyncHistory).order_by(SyncHistory.id)))


def test_fecha_inicio_resuelve_primer_bloque_igual_o_posterior(
    settings: Settings, session: Session
) -> None:
    """El primer bloque con timestamp >= medianoche UTC; se guarda en start_block y checkpoint."""
    cases = [(0, 48), (900, 48), (-900, 49)]
    for offset, expected in cases:
        session.query(SyncHistory).delete()
        session.flush()
        rpc = FakeRpc(offset=offset)
        result = _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]

        assert result.status == "completed"
        assert result.start_block == expected
        row = _history(session)[-1]
        assert row.start_block == expected
        assert row.checkpoint["start_date"] == START.isoformat()


def test_decodifica_transfer_con_importe_exacto(settings: Settings, session: Session) -> None:
    """Un Transfer de 1,5 USDC se guarda con Decimal exacto, direcciones en minúsculas y confirmado."""
    mixed_case = "0x" + "AB" * 20
    rpc = FakeRpc([_transfer(mixed_case, WALLET_A, 1_500_000, block=60)])
    _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]

    (row,) = _rows(session)
    assert row.amount == Decimal("1.5")
    assert isinstance(row.amount, Decimal)
    assert row.direction == "incoming"
    assert row.from_address == mixed_case.lower()
    assert row.to_address == WALLET_A
    assert row.confirmation_status == "confirmed"
    assert row.reorged_at is None
    assert row.confirmations == 100 - 60
    assert as_utc(row.block_timestamp) == datetime.fromtimestamp(
        MIDNIGHT_2026_01_01 + 60 * 1800, tz=UTC
    )
    assert set(row.raw_payload) == {
        "address",
        "topics",
        "data",
        "blockNumber",
        "transactionHash",
        "logIndex",
    }


def test_un_lote_usa_dos_consultas_de_logs_para_todas_las_carteras(
    settings: Settings, session: Session
) -> None:
    """Los topics OR agrupan las dos carteras propias en una consulta por dirección."""
    rpc = FakeRpc(latest=50, max_block_range=100)
    result = _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]
    assert result.status == "completed"
    assert len(rpc.get_logs_calls) == 2


def test_fallback_a_consultas_por_cartera_cuando_el_rpc_rechaza_or_topics(
    settings: Settings, session: Session
) -> None:
    """Un RPC que rechaza topics OR cae a consultas individuales sin perder eventos."""
    from web3.exceptions import Web3RPCError

    logs = [_transfer(EXTERNAL, WALLET_A, 1_000_000, block=50)]

    class NoOrRpc(FakeRpc):
        def get_logs(
            self,
            *,
            from_block: int,
            to_block: int,
            address: str | None = None,
            topics: list[Any] | None = None,
        ) -> list[dict[str, Any]]:
            if topics is not None and isinstance(topics[1], list):
                raise Web3RPCError({"code": -32602, "message": "invalid params"})
            return super().get_logs(
                from_block=from_block, to_block=to_block, address=address, topics=topics
            )

    rpc = NoOrRpc(logs, latest=50, max_block_range=100)
    result = _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]
    assert result.status == "completed"
    assert result.records_inserted == 1
    assert rpc.supports_or_topics is False
    assert len(rpc.get_logs_calls) == 4


def test_repetir_sincronizacion_no_duplica_eventos(settings: Settings, session: Session) -> None:
    """Repetir el mismo rango no inserta filas nuevas y cuenta los eventos ya existentes."""
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=60),
        _transfer(EXTERNAL, WALLET_B, 2_000_000, block=70),
    ]
    first = _sync(session, _cfg(settings), FakeRpc(logs), BASE)  # type: ignore[arg-type]
    assert first.records_inserted == 2

    for row in _history(session):
        row.checkpoint = {"start_date": START.isoformat()}
    session.flush()

    second = _sync(session, _cfg(settings), FakeRpc(logs), BASE)  # type: ignore[arg-type]
    assert second.records_inserted == 0
    assert second.records_skipped == 2
    assert len(_rows(session)) == 2


def test_reanuda_desde_ultimo_bloque_completado(settings: Settings, session: Session) -> None:
    """Con punto de control en 60, la consulta de logs empieza en 61 y no en start_block."""
    session.add(
        SyncHistory(
            source_type="blockchain",
            provider="json-rpc",
            target="base",
            start_block=48,
            status="failed",
            checkpoint={"start_date": START.isoformat(), "last_completed_block": 60},
        )
    )
    session.flush()
    rpc = FakeRpc([_transfer(EXTERNAL, WALLET_A, 1, block=65)])

    result = _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]

    assert result.start_block == 48
    assert min(rpc.get_logs_calls) == 61
    assert 48 not in rpc.get_logs_calls
    assert result.records_inserted == 1


def test_fallo_rpc_guarda_error_saneado_y_reanuda(settings: Settings, session: Session) -> None:
    """Fallo en el segundo lote: estado failed, error saneado, primer lote en el punto de control."""
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
        _transfer(EXTERNAL, WALLET_A, 3_000_000, block=62),
    ]
    failing = FakeRpc(logs, fail_from=58)
    result = _sync(session, _cfg(settings), failing, BASE)  # type: ignore[arg-type]

    assert result.status == "failed"
    assert result.end_block == 57
    assert result.error_summary is not None
    assert "SECRETKEY" not in result.error_summary
    assert "https://" not in result.error_summary
    assert result.error_summary.startswith("RuntimeError:")
    row = _history(session)[-1]
    assert row.status == "failed"
    assert row.error_summary == result.error_summary
    assert row.checkpoint["last_completed_block"] == 57
    assert len(_rows(session)) == 1

    healthy = FakeRpc(logs)
    resumed = _sync(session, _cfg(settings), healthy, BASE)  # type: ignore[arg-type]

    assert resumed.status == "completed"
    assert min(healthy.get_logs_calls) == 58
    assert resumed.records_inserted == 1
    assert len(_rows(session)) == 2


def test_rango_rechazado_reduce_el_lote_y_continua(settings: Settings, session: Session) -> None:
    """Si el nodo anuncia un tope menor, se reduce el rango y se reintenta el mismo lote."""
    from web3.exceptions import Web3RPCError

    logs = [_transfer(EXTERNAL, WALLET_A, 1_000_000, block=50)]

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

    rpc = CappedRpc(logs, latest=100, max_block_range=100)
    result = _sync(session, _cfg(settings), rpc, BASE)  # type: ignore[arg-type]
    assert result.status == "completed"
    assert result.records_inserted == 1
    assert rpc.max_block_range == 20
    assert min(rpc.get_logs_calls) == 48


def test_web3_rpc_error_cierra_fila_como_failed(settings: Settings, session: Session) -> None:
    """Un Web3RPCError distinto de rango marca la fila failed, no running."""
    from web3.exceptions import Web3RPCError

    class BrokenRpc(FakeRpc):
        def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
            raise Web3RPCError({"code": -32000, "message": "server error"})

    result = _sync(session, _cfg(settings), BrokenRpc(), BASE)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.error_summary is not None
    assert result.error_summary.startswith("Web3RPCError:")
    assert _history(session)[-1].status == "failed"


def test_http_error_no_retryable_registra_fallo_saneado(
    settings: Settings, session: Session
) -> None:
    """Un HTTPError 403 del RPC queda como failed con resumen saneado, sin traceback."""
    from requests import HTTPError, Response

    class ForbiddenRpc(FakeRpc):
        def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
            response = Response()
            response.status_code = 403
            response.url = SECRET_URL
            raise HTTPError("403 Client Error: Forbidden", response=response)

    result = _sync(session, _cfg(settings), ForbiddenRpc(), BASE)  # type: ignore[arg-type]
    assert result.status == "failed"
    assert result.error_summary is not None
    assert result.error_summary.startswith("HTTPError:")
    assert "SECRETKEY" not in result.error_summary
    assert _history(session)[-1].status == "failed"


def test_transferencia_interna_no_cambia_saldo(settings: Settings, session: Session) -> None:
    """A→B interno se guarda una vez como outgoing y no altera el saldo; el externo sí."""
    logs = [
        _transfer(EXTERNAL, WALLET_A, 5_000_000, block=60),
        _transfer(WALLET_A, WALLET_B, 2_000_000, block=61),
        _transfer(WALLET_A, EXTERNAL, 1_000_000, block=62),
    ]
    _sync(session, _cfg(settings), FakeRpc(logs), BASE)  # type: ignore[arg-type]

    rows = _rows(session)
    internal = [r for r in rows if r.to_address == WALLET_B]
    assert len(internal) == 1
    assert internal[0].direction == "outgoing"
    assert internal[0].from_address == WALLET_A
    assert len([r for r in rows if r.direction == "incoming" and r.to_address == WALLET_B]) == 0

    balances = AccountingService(session)._asset_balances()
    assert balances[ASSET_CODE][BASE] == Decimal("4")


def test_fecha_futura_no_escribe_historial(settings: Settings, session: Session) -> None:
    """Una fecha de inicio posterior al último bloque no escribe en sync_history."""
    future = date(2030, 1, 1)
    with pytest.raises(ValueError, match="posterior al último bloque"):
        _sync(
            session,
            _cfg(settings),
            FakeRpc(),
            BASE,
            network=_network(BASE, sync_start_date=future),
        )  # type: ignore[arg-type]
    assert _history(session) == []


def test_sin_fecha_de_inicio_empieza_en_el_bloque_cero(
    settings: Settings, session: Session
) -> None:
    """Con sync_start_date vacía, la primera sincronización arranca en el bloque 0."""
    resultado = _sync(
        session,
        _cfg(settings),
        FakeRpc(),
        BASE,
        network=_network(BASE, sync_start_date=None),
    )  # type: ignore[arg-type]

    assert resultado.start_block == 0
    assert _history(session)[-1].checkpoint["start_date"] == "genesis"


def test_fecha_cambiada_conserva_start_block(settings: Settings, session: Session) -> None:
    """Tras sincronizar, cambiar la fecha no mueve el start_block ya registrado."""
    _sync(session, _cfg(settings), FakeRpc(), BASE)  # type: ignore[arg-type]
    assert _history(session)[-1].start_block == 48

    result = _sync(
        session,
        _cfg(settings),
        FakeRpc(),
        BASE,
        network=_network(BASE, sync_start_date=date(2026, 1, 5)),
    )  # type: ignore[arg-type]

    assert result.start_block == 48
    assert _history(session)[-1].start_block == 48
    assert _history(session)[-1].checkpoint["start_date"] == START.isoformat()


def test_red_sin_carteras_no_consulta_logs(settings: Settings, session: Session) -> None:
    """Sin carteras en la base, no hay consultas de logs y la ejecución completa a cero."""
    rpc = FakeRpc()
    result = sync_chain(session, _cfg(settings), rpc, NETWORK_BY_CHAIN[BASE])  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.records_inserted == 0
    assert rpc.get_logs_calls == []


def test_chain_id_distinto_deja_ejecucion_fallida(settings: Settings, session: Session) -> None:
    """Un RPC con otro chain_id deja la ejecución failed con error saneado y sin consultar logs."""

    class _Eth:
        chain_id = 1
        block_number = 100

    class _Web3:
        eth = _Eth()

    rpc = RpcClient(network=NETWORK_BY_CHAIN[BASE], rpc_url=SECRET_URL)
    rpc._w3 = _Web3()
    result = _sync(session, _cfg(settings), rpc, BASE)

    assert result.status == "failed"
    assert result.error_summary is not None
    assert "chain_id=1" in result.error_summary
    assert _history(session)[-1].status == "failed"
    assert _rows(session) == []


def test_log_no_transfer_cuenta_como_omitido(settings: Settings, session: Session) -> None:
    """Un log con cuatro topics (ERC-721) no se inserta y suma a records_skipped."""
    erc721 = _transfer(EXTERNAL, WALLET_A, 1, block=60)
    erc721["topics"].append("0x" + "1" * 64)
    logs = [erc721, _transfer(EXTERNAL, WALLET_A, 1_000_000, block=61)]

    result = _sync(session, _cfg(settings), FakeRpc(logs), BASE)  # type: ignore[arg-type]

    assert result.records_inserted == 1
    assert result.records_skipped == 1


def test_evento_repetido_en_el_lote_no_se_duplica(settings: Settings, session: Session) -> None:
    """RF-06: el mismo log devuelto dos veces en un lote se inserta una vez y cuenta como omitido."""
    log = _transfer(EXTERNAL, WALLET_A, 1_000_000, block=60)
    result = _sync(session, _cfg(settings), FakeRpc([log, dict(log)]), BASE)  # type: ignore[arg-type]

    assert result.records_inserted == 1
    assert result.records_skipped == 1
    assert len(_rows(session)) == 1


def test_ensure_chain_token_es_idempotente(session: Session) -> None:
    """La primera llamada crea activo y token USDC; repetirla no crea filas nuevas."""
    first = ensure_chain_token(session, BASE, CONTRACT)
    second = ensure_chain_token(session, BASE, CONTRACT)
    session.flush()

    assert first.id == second.id
    assert first.symbol == "USDC"
    assert first.decimals == 6
    assert first.is_native_issuance is True
    assert len(session.scalars(select(Asset)).all()) == 1
    assert len(session.scalars(select(Token)).all()) == 1


def test_ensure_chain_token_rechaza_puenteado(session: Session) -> None:
    with pytest.raises(ValueError, match="no es una emisión"):
        ensure_chain_token(session, BASE, "0xd9aaec86b65d86f6a7b5b1b0c42ffa531710b6ca")


def test_cliente_no_expone_metodos_de_escritura() -> None:
    """RNF-13: el cliente solo expone lectura y usa solo los métodos eth de lectura."""
    read_only = {
        "block_number",
        "block_timestamp",
        "chain_id",
        "get_logs",
        "url",
        "w3",
        "max_block_range",
        "request_timeout",
    }
    public = {name for name in dir(RpcClient) if not name.startswith("_")}
    assert public <= read_only | {"network", "rpc_url", "rate_limiter", "retry_policy"}

    source = Path(rpc_module.__file__).read_text(encoding="utf-8")
    used = set(re.findall(r"w3\.eth\.(\w+)", source))
    assert used <= {"chain_id", "block_number", "get_block", "get_logs"}
    blockchain_dir = Path(rpc_module.__file__).parent
    for path in blockchain_dir.glob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        for forbidden in ("send_raw_transaction", "sign_transaction", "eth_sendrawtransaction"):
            assert forbidden not in text, f"{forbidden} en {path.name}"


def test_wallet_service_overview_vacio(settings: Settings, session: Session) -> None:
    """Sin sincronizar, la vista no tiene movimientos y cada red figura como not_run."""
    _seed_wallets(session)
    data = WalletService(session, _cfg(settings)).overview()

    assert data["movements"] == []
    assert data["balances"] == []
    assert {row["status"] for row in data["sync"]} == {"not_run"}


def test_wallet_service_overview_sin_datos_internos(settings: Settings, session: Session) -> None:
    """La vista lista movimientos con contraparte y sin raw_payload."""
    _sync(
        session,
        _cfg(settings),
        FakeRpc([_transfer(EXTERNAL, WALLET_A, 1_500_000, block=60)]),
        BASE,  # type: ignore[arg-type]
    )
    data = WalletService(session, _cfg(settings)).overview()

    (movement,) = data["movements"]
    assert movement["direction"] == "incoming"
    assert movement["counterparty"] == EXTERNAL
    assert movement["amount"] == Decimal("1.5")
    assert all("raw_payload" not in movement for movement in data["movements"])
    assert data["balances"][0]["amount"] == Decimal("1.5")
    base_sync = next(row for row in data["sync"] if row["network"] == "base")
    assert base_sync["status"] == "completed"
    assert base_sync["start_block"] == 48


def test_reset_chain_sync_sin_fecha_en_catalogo_es_error(
    settings: Settings, session: Session
) -> None:
    """Sin fecha de inicio en el catálogo ni en el reset, se rechaza sin escribir historial."""
    red = session.scalar(select(CatalogNetwork).where(CatalogNetwork.chain_id == BASE))
    assert red is not None
    red.sync_start_date = None
    session.commit()

    with pytest.raises(DomainError) as info:
        WalletService(session, _cfg(settings)).reset_chain_sync(BASE)
    assert info.value.code == "SINCRONIZACION_NO_VALIDA"
    assert _history(session) == []


def test_wallet_service_sync_all_no_detiene_redes_con_error(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sync_all devuelve un resultado por red aunque una sincronización falle."""
    from crypto_manager.blockchain import sync as sync_module

    _seed_wallets(session)
    redes = WalletService(session, _cfg(settings)).active_chain_ids()
    primera = redes[0]

    def falso_sync(
        sesion: Session, cfg: Any, rpc: Any, network: NetworkConfig, *args: Any, **kwargs: Any
    ) -> Any:
        if network.chain_id == primera:
            raise ValueError("fallo simulado de red")
        return sync_module.SyncResult(status="completed", start_block=0, end_block=1)

    monkeypatch.setattr(sync_module, "sync_chain", falso_sync)
    outcomes = WalletService(session, _cfg(settings)).sync_all()

    assert {row["chain_id"] for row in outcomes} == set(redes)
    fallida = next(row for row in outcomes if row["chain_id"] == primera)
    assert fallida["status"] == "failed"


def test_error_de_base_de_datos_no_se_captura_en_el_lote(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-06: un error de BD en el segundo lote sale al llamador; no queda punto de control."""
    from sqlalchemy.exc import OperationalError

    from crypto_manager.blockchain import sync as sync_module

    original = sync_module._write_batch
    calls = {"n": 0}

    def failing_write(*args: Any, **kwargs: Any) -> tuple[int, int]:
        calls["n"] += 1
        if calls["n"] == 2:
            raise OperationalError("INSERT", {}, Exception("disco lleno"))
        return original(*args, **kwargs)

    monkeypatch.setattr(sync_module, "_write_batch", failing_write)
    with pytest.raises(OperationalError):
        _sync(
            session,
            _cfg(settings),
            FakeRpc([_transfer(EXTERNAL, WALLET_A, 1, block=50)]),
            BASE,  # type: ignore[arg-type]
        )
    session.rollback()
    assert _rows(session) == []
    assert _history(session) == []


class _Corte(BaseException):
    """Simula la muerte del proceso: no es Exception, así que no lo captura el lote."""


class _CortaAlLeer(FakeRpc):
    """Igual que FakeRpc, pero el proceso muere al pedir logs desde ``cut_from``."""

    def __init__(self, logs: list[dict[str, Any]], *, cut_from: int) -> None:
        super().__init__(logs)
        self.cut_from = cut_from

    def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
        if kwargs["from_block"] == self.cut_from:
            self.get_logs_calls.append(kwargs["from_block"])
            raise _Corte()
        return super().get_logs(**kwargs)


def _progreso(engine: Any) -> list[tuple[str, dict[str, Any] | None]]:
    """Filas de sync_history leídas desde otra sesión, como las vería otro proceso."""
    with Session(engine) as other:
        rows = other.scalars(select(SyncHistory).order_by(SyncHistory.id)).all()
        return [(row.status, row.checkpoint) for row in rows]


def _eventos_visibles(engine: Any) -> int:
    with Session(engine) as other:
        return len(other.scalars(select(BlockchainTransaction)).all())


BATCH_LOGS = [
    _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
    _transfer(EXTERNAL, WALLET_B, 2_000_000, block=60),
    _transfer(EXTERNAL, WALLET_A, 3_000_000, block=70),
    _transfer(EXTERNAL, WALLET_B, 4_000_000, block=95),
]


def test_lote_confirmado_es_visible_desde_otra_sesion(
    settings: Settings, engine: Any, session: Session
) -> None:
    """RF-14: cada lote confirmado aparece desde otra sesión mientras la ejecución sigue running."""
    observaciones: list[tuple[list[Any], int]] = []

    def confirmar() -> None:
        session.commit()
        observaciones.append((_progreso(engine), _eventos_visibles(engine)))

    # Con max_block_range=10 y latest=100 hay seis lotes: 48-57, 58-67, 68-77, 78-87, 88-97, 98-100.
    result = _sync(
        session,
        _cfg(settings),
        FakeRpc(BATCH_LOGS),
        BASE,
        on_batch_committed=confirmar,  # type: ignore[arg-type]
    )

    tras_segundo_lote = observaciones[1]
    assert tras_segundo_lote[0] == [
        ("running", {"start_date": START.isoformat(), "last_completed_block": 67})
    ]
    assert tras_segundo_lote[1] == 2  # eventos de los bloques 50 y 60
    tras_primer_lote = observaciones[0]
    assert tras_primer_lote[0][0][0] == "running"
    assert tras_primer_lote[0][0][1]["last_completed_block"] == 57
    assert observaciones[-1][0][-1][0] == "completed"
    assert result.status == "completed"
    assert result.records_inserted == 4


def test_corte_entre_lotes_reanuda_sin_duplicar(
    settings: Settings, engine: Any, session: Session
) -> None:
    """Escenario 8 y RF-07: el proceso muere en el tercer lote; la ejecución siguiente parte de
    68 y no vuelve a insertar los eventos ya confirmados."""
    cfg = _cfg(settings)
    rpc_corto = _CortaAlLeer(BATCH_LOGS, cut_from=68)
    with pytest.raises(_Corte):
        _sync(session, cfg, rpc_corto, BASE, on_batch_committed=session.commit)  # type: ignore[arg-type]
    session.rollback()

    assert _progreso(engine) == [
        ("running", {"start_date": START.isoformat(), "last_completed_block": 67})
    ]
    assert _eventos_visibles(engine) == 2

    rpc = FakeRpc(BATCH_LOGS)
    with Session(engine) as nueva:
        result = _sync(nueva, cfg, rpc, BASE, on_batch_committed=nueva.commit)  # type: ignore[arg-type]

    assert min(rpc.get_logs_calls) == 68
    assert 48 not in rpc.get_logs_calls
    assert result.status == "completed"
    assert result.records_inserted == 2  # bloques 70 y 95; 50 y 60 ya estaban
    assert result.records_skipped == 0
    with Session(engine) as final:
        rows = final.scalars(select(BlockchainTransaction)).all()
        claves = {(row.tx_hash, row.log_index) for row in rows}
    assert len(rows) == 4
    assert len(claves) == 4


def test_sin_callback_no_confirma_lotes(settings: Settings, engine: Any, session: Session) -> None:
    """CB-08: sin callback, nada se ve desde otra sesión hasta que el llamador confirma."""
    visto_durante: list[tuple[list[Any], int]] = []

    class _Observa(FakeRpc):
        def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
            if kwargs["from_block"] == 68:  # ya han pasado dos lotes completos
                visto_durante.append((_progreso(engine), _eventos_visibles(engine)))
            return super().get_logs(**kwargs)

    result = _sync(session, _cfg(settings), _Observa(BATCH_LOGS), BASE)  # type: ignore[arg-type]

    assert result.status == "completed"
    # Cada lote lanza dos consultas de logs; todas ven la base vacía.
    assert visto_durante
    assert all(visto == ([], 0) for visto in visto_durante)
    session.rollback()
    assert _progreso(engine) == []
    assert _eventos_visibles(engine) == 0


def test_sin_callback_la_ejecucion_es_una_sola_transaccion(
    settings: Settings, engine: Any, session: Session
) -> None:
    """CB-08: sin callback, el llamador confirma y se ve el resultado completo."""
    _sync(session, _cfg(settings), FakeRpc(BATCH_LOGS), BASE)  # type: ignore[arg-type]
    assert _progreso(engine) == []
    session.commit()
    estados = [estado for estado, _ in _progreso(engine)]
    assert estados == ["completed"]
    assert _eventos_visibles(engine) == 4


def test_callback_se_llama_por_lote_y_al_cerrar(settings: Settings, session: Session) -> None:
    """Un callback por lote completado y otro al cerrar la ejecución: seis lotes, siete llamadas."""
    llamadas: list[int] = []
    _sync(
        session,
        _cfg(settings),
        FakeRpc(BATCH_LOGS),  # type: ignore[arg-type]
        BASE,
        on_batch_committed=lambda: llamadas.append(1),
    )
    assert len(llamadas) == 7


def test_fallo_de_lote_se_confirma_con_callback(
    settings: Settings, engine: Any, session: Session
) -> None:
    """RF-08 y RF-14: el fallo del segundo lote se confirma y se ve desde otra sesión, saneado."""
    llamadas: list[int] = []

    def confirmar() -> None:
        session.commit()
        llamadas.append(1)

    result = _sync(
        session,
        _cfg(settings),
        FakeRpc(BATCH_LOGS, fail_from=58),  # type: ignore[arg-type]
        BASE,
        on_batch_committed=confirmar,
    )

    assert result.status == "failed"
    assert len(llamadas) == 2  # un lote completado y el fallo
    with Session(engine) as other:
        fila = other.scalars(select(SyncHistory)).one()
        assert fila.status == "failed"
        assert fila.checkpoint["last_completed_block"] == 57
        assert fila.error_summary is not None
        assert SECRET_URL not in fila.error_summary
        assert "SECRETKEY" not in fila.error_summary


def test_fallo_al_leer_el_bloque_inicial_se_confirma_con_callback(
    settings: Settings, engine: Any, session: Session
) -> None:
    """Un fallo antes del primer lote también se confirma; el callback se llama una vez."""

    class _SinBloque(FakeRpc):
        def block_number(self) -> int:
            raise RuntimeError(f"Fallo RPC en {self.url}")

    llamadas: list[int] = []

    def confirmar() -> None:
        session.commit()
        llamadas.append(1)

    result = _sync(
        session,
        _cfg(settings),
        _SinBloque([]),  # type: ignore[arg-type]
        BASE,
        on_batch_committed=confirmar,
    )

    assert result.status == "failed"
    assert len(llamadas) == 1
    estados = [estado for estado, _ in _progreso(engine)]
    assert estados == ["failed"]


class _CancelaAlLeer(FakeRpc):
    """Activa el evento de cancelación al leer el lote ``cancel_from`` (CB-02)."""

    def __init__(
        self, logs: list[dict[str, Any]], *, cancel: threading.Event, cancel_from: int
    ) -> None:
        super().__init__(logs)
        self.cancel = cancel
        self.cancel_from = cancel_from

    def get_logs(self, **kwargs: Any) -> list[dict[str, Any]]:
        if kwargs["from_block"] == self.cancel_from:
            self.cancel.set()
        return super().get_logs(**kwargs)


def test_snapshots_de_progreso_tras_el_objetivo_y_por_lote(
    settings: Settings, session: Session
) -> None:
    """RF-02: un snapshot al conocer el objetivo y otro por lote confirmado, con cifras reales."""
    snapshots: list[dict[str, Any]] = []
    result = _sync(
        session,
        _cfg(settings),
        FakeRpc(BATCH_LOGS),
        BASE,
        progress=snapshots.append,
    )  # type: ignore[arg-type]

    assert result.status == "completed"
    base = {"chain_id": BASE, "network": "base", "target_block": 100, "batch_size": 10}
    assert snapshots == [
        {**base, "last_completed_block": None},
        {**base, "last_completed_block": 57},
        {**base, "last_completed_block": 67},
        {**base, "last_completed_block": 77},
        {**base, "last_completed_block": 87},
        {**base, "last_completed_block": 97},
        {**base, "last_completed_block": 100},
    ]


def test_cancelar_entre_lotes_cierra_fila_cancelled_con_checkpoint(
    settings: Settings, session: Session
) -> None:
    """RF-03 y escenario 3: el evento entre lotes cierra la fila y conserva el punto de control."""
    cancel = threading.Event()
    snapshots: list[dict[str, Any]] = []
    confirmaciones = 0

    def confirmar() -> None:
        nonlocal confirmaciones
        confirmaciones += 1
        if confirmaciones == 1:
            cancel.set()

    rpc = FakeRpc(BATCH_LOGS)
    result = _sync(
        session,
        _cfg(settings),
        rpc,
        BASE,
        on_batch_committed=confirmar,
        progress=snapshots.append,
        cancel_event=cancel,
    )  # type: ignore[arg-type]

    assert result.status == "cancelled"
    assert result.end_block == 57
    assert result.records_inserted == 1
    # El segundo lote no se consulta: dos lecturas (salientes y entrantes) del primero.
    assert rpc.get_logs_calls == [48, 48]
    assert snapshots == [
        {
            "chain_id": BASE,
            "network": "base",
            "last_completed_block": None,
            "target_block": 100,
            "batch_size": 10,
        },
        {
            "chain_id": BASE,
            "network": "base",
            "last_completed_block": 57,
            "target_block": 100,
            "batch_size": 10,
        },
    ]
    row = _history(session)[-1]
    assert row.status == "cancelled"
    assert row.end_block == 57
    assert row.finished_at is not None
    assert row.checkpoint == {"start_date": START.isoformat(), "last_completed_block": 57}


def test_cancelada_reanuda_desde_el_checkpoint_sin_repetir(
    settings: Settings, session: Session
) -> None:
    """RF-05: una fila cancelled no adelanta ni pierde el punto de control del último lote."""
    cancel = threading.Event()

    first = _sync(
        session,
        _cfg(settings),
        FakeRpc(BATCH_LOGS),
        BASE,
        on_batch_committed=cancel.set,
        cancel_event=cancel,
    )  # type: ignore[arg-type]
    assert first.status == "cancelled"

    rpc = FakeRpc(BATCH_LOGS)
    second = _sync(session, _cfg(settings), rpc, BASE, on_batch_committed=session.commit)  # type: ignore[arg-type]

    assert second.status == "completed"
    assert min(rpc.get_logs_calls) == 58
    assert 48 not in rpc.get_logs_calls
    assert second.records_inserted == 3  # bloques 60, 70 y 95; el 50 ya estaba
    assert len(_rows(session)) == 4


def test_cancelar_antes_del_primer_lote_deja_el_checkpoint_de_apertura(
    settings: Settings, session: Session
) -> None:
    """CB-01: cancelación previa cierra la fila cancelled sin end_block y sin leer logs."""
    cancel = threading.Event()
    cancel.set()
    rpc = FakeRpc(BATCH_LOGS)
    snapshots: list[dict[str, Any]] = []

    result = _sync(
        session,
        _cfg(settings),
        rpc,
        BASE,
        progress=snapshots.append,
        cancel_event=cancel,
    )  # type: ignore[arg-type]

    assert result.status == "cancelled"
    assert result.end_block is None
    assert result.records_inserted == 0
    assert rpc.get_logs_calls == []
    assert snapshots == [
        {
            "chain_id": BASE,
            "network": "base",
            "last_completed_block": None,
            "target_block": 100,
            "batch_size": 10,
        }
    ]
    row = _history(session)[-1]
    assert row.status == "cancelled"
    assert row.end_block is None
    assert row.finished_at is not None
    assert row.checkpoint == {"start_date": START.isoformat()}

    # Sin lote confirmado, la ejecución siguiente vuelve a arrancar en start_block.
    sano = FakeRpc(BATCH_LOGS)
    reasumida = _sync(session, _cfg(settings), sano, BASE)  # type: ignore[arg-type]
    assert reasumida.status == "completed"
    assert min(sano.get_logs_calls) == 48


def test_cancelar_antes_del_primer_lote_con_checkpoint_previo(
    settings: Settings, session: Session
) -> None:
    """CB-01 con checkpoint previo: end_block vale el bloque desde el que se reanudó.

    Sin lotes confirmados el checkpoint de la fila no lleva ``last_completed_block``: la
    reanudación toma el del checkpoint previo más reciente y no repite los eventos insertados.
    """
    cfg = _cfg(settings)
    cancel1 = threading.Event()
    primera = _sync(
        session,
        cfg,
        FakeRpc(BATCH_LOGS),
        BASE,
        on_batch_committed=cancel1.set,
        cancel_event=cancel1,
    )  # type: ignore[arg-type]
    assert primera.status == "cancelled"
    assert primera.end_block == 57  # un lote confirmado deja el checkpoint en 57
    assert len(_rows(session)) == 1  # evento del bloque 50

    # Ejecución reanudada en 58 e interrumpida antes de confirmar su primer lote.
    cancel2 = threading.Event()
    cancel2.set()
    rpc_corto = FakeRpc(BATCH_LOGS)
    segunda = _sync(
        session,
        cfg,
        rpc_corto,
        BASE,
        cancel_event=cancel2,
    )  # type: ignore[arg-type]

    assert segunda.status == "cancelled"
    assert segunda.end_block == 57  # conserva el bloque de reanudación, no queda vacío
    assert segunda.records_inserted == 0
    assert rpc_corto.get_logs_calls == []
    fila = _history(session)[-1]
    assert fila.status == "cancelled"
    assert fila.end_block == 57
    assert fila.finished_at is not None
    assert "last_completed_block" not in fila.checkpoint
    assert len(_rows(session)) == 1  # los eventos ya insertados se conservan

    # La ejecución siguiente reanuda desde el checkpoint previo más reciente, 57 + 1.
    sana = FakeRpc(BATCH_LOGS)
    tercera = _sync(session, cfg, sana, BASE)  # type: ignore[arg-type]

    assert tercera.status == "completed"
    assert min(sana.get_logs_calls) == 58
    assert 48 not in sana.get_logs_calls
    assert tercera.records_inserted == 3  # bloques 60, 70 y 95; el 50 no se repite
    assert len(_rows(session)) == 4


def test_cancelar_dentro_de_un_lote_se_aplica_al_confirmarlo(
    settings: Settings, session: Session
) -> None:
    """CB-02: lo pedido a mitad de lote termina y confirma ese lote antes de cerrar cancelled."""
    cancel = threading.Event()
    rpc = _CancelaAlLeer(BATCH_LOGS, cancel=cancel, cancel_from=58)
    confirmaciones: list[int] = []

    result = _sync(
        session,
        _cfg(settings),
        rpc,
        BASE,
        on_batch_committed=lambda: confirmaciones.append(1),
        cancel_event=cancel,
    )  # type: ignore[arg-type]

    assert result.status == "cancelled"
    assert result.end_block == 67
    assert result.records_inserted == 2  # eventos de los bloques 50 y 60
    assert set(rpc.get_logs_calls) == {48, 58}
    assert len(rpc.get_logs_calls) == 4
    assert len(confirmaciones) == 3  # dos lotes confirmados y el cierre cancelled
    row = _history(session)[-1]
    assert row.status == "cancelled"
    assert row.checkpoint == {"start_date": START.isoformat(), "last_completed_block": 67}
    assert len(_rows(session)) == 2


def test_sync_omite_red_y_token_inactivos(settings: Settings, session: Session) -> None:
    """RF-10 y CB-05: un token dado de baja no se sigue y una red dada de baja se omite sin error."""
    _seed_wallets(session)
    CatalogService(session).deactivate_token(BASE, CONTRACT, reason="prueba")
    session.flush()

    rpc = FakeRpc()
    result = sync_chain(session, _cfg(settings), rpc, NETWORK_BY_CHAIN[BASE])  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.records_inserted == 0
    assert rpc.get_logs_calls == []

    CatalogService(session).deactivate_network(POLYGON, reason="prueba")
    session.flush()
    antes = len(_history(session))
    from crypto_manager.operations.service import WalletService

    omitida = WalletService(session, _cfg(settings)).sync_chain(POLYGON)

    assert omitida["status"] == "omitted"
    assert omitida["error_summary"] is None
    assert len(_history(session)) == antes
