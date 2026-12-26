"""Sincronización on-chain de solo lectura: fecha de inicio, activo USDC y eventos Transfer."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from requests import HTTPError
from sqlalchemy import select
from sqlalchemy.orm import Session
from web3.exceptions import Web3RPCError

from crypto_manager.blockchain.networks import (
    contracts_for_chain,
    get_network,
    validate_contract,
)
from crypto_manager.blockchain.rpc import RpcClient, is_invalid_params
from crypto_manager.blockchain.transfers import (
    TRANSFER_TOPIC,
    TransferLog,
    amount_from_raw,
    decode_transfer_log,
)
from crypto_manager.blockchain.wallets import seed_default_wallets
from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings
from crypto_manager.models import Asset, BlockchainTransaction, SyncHistory, Token, Wallet
from crypto_manager.models.types import utcnow

USDC_DECIMALS = 6
USDC_SYMBOL = "USDC"
ASSET_TYPE_CRYPTO = "crypto"
ERROR_SUMMARY_LIMIT = 500
CONFIRMED = "confirmed"
DIRECTION_INCOMING = "incoming"
DIRECTION_OUTGOING = "outgoing"


@dataclass(frozen=True)
class SyncResult:
    """Resultado de una ejecución de sincronización de una red."""

    status: str
    start_block: int | None
    end_block: int | None
    records_inserted: int = 0
    records_skipped: int = 0
    error_summary: str | None = None


def _start_timestamp(start_date: date) -> int:
    """Medianoche UTC de la fecha, en segundos Unix."""
    return int(datetime(start_date.year, start_date.month, start_date.day, tzinfo=UTC).timestamp())


def _registered_start_date(session: Session, network_name: str, requested: date) -> str:
    """Fecha de la primera resolución de la red (CB-04); si no hay, la solicitada."""
    checkpoint = session.scalars(
        select(SyncHistory.checkpoint)
        .where(
            SyncHistory.source_type == "blockchain",
            SyncHistory.target == network_name,
            SyncHistory.start_block.is_not(None),
        )
        .order_by(SyncHistory.id.desc())
        .limit(1)
    ).first()
    if isinstance(checkpoint, dict) and checkpoint.get("start_date"):
        return str(checkpoint["start_date"])
    return requested.isoformat()


def _stored_start_block(session: Session, network_name: str) -> int | None:
    """Bloque inicial ya registrado para la red en la última sincronización, si existe."""
    return session.scalars(
        select(SyncHistory.start_block)
        .where(
            SyncHistory.source_type == "blockchain",
            SyncHistory.target == network_name,
            SyncHistory.start_block.is_not(None),
        )
        .order_by(SyncHistory.id.desc())
        .limit(1)
    ).first()


def resolve_start_block(session: Session, rpc: RpcClient, chain_id: int, start_date: date) -> int:
    """Devuelve el primer bloque con timestamp igual o posterior a la fecha de inicio.

    Si la red ya tiene un ``start_block`` registrado, lo reutiliza sin consultar la cadena.
    Si no, busca por bisección sobre ``eth_getBlockByNumber``. Lanza ``ValueError`` si la
    fecha es posterior al último bloque.
    """
    network = get_network(chain_id)
    stored = _stored_start_block(session, network.name)
    if stored is not None:
        return stored

    target = _start_timestamp(start_date)
    latest = rpc.block_number()
    if rpc.block_timestamp(latest) < target:
        raise ValueError(
            f"CHAIN_SYNC_START_DATE {start_date.isoformat()} es posterior al último bloque "
            f"de {network.name}"
        )

    low, high = 0, latest
    while low < high:
        middle = (low + high) // 2
        if rpc.block_timestamp(middle) >= target:
            high = middle
        else:
            low = middle + 1
    return low


def ensure_chain_token(session: Session, chain_id: int, contract_address: str) -> Token:
    """Crea o reutiliza el activo y el token USDC de la red a partir de VERIFIED_CONTRACTS.

    Repetir la llamada no crea filas nuevas. Lanza ``ValueError`` si el contrato no está
    registrado como emisión nativa verificada.
    """
    asset_code, checksum = validate_contract(chain_id, contract_address)
    network = get_network(chain_id)

    asset = session.scalars(select(Asset).where(Asset.code == asset_code)).first()
    if asset is None:
        asset = Asset(
            code=asset_code,
            name=f"{USDC_SYMBOL} {network.name.capitalize()}",
            asset_type=ASSET_TYPE_CRYPTO,
            decimals=USDC_DECIMALS,
        )
        session.add(asset)
        session.flush()

    token = session.scalars(
        select(Token).where(Token.chain_id == chain_id, Token.contract_address == checksum)
    ).first()
    if token is None:
        token = Token(
            chain_id=chain_id,
            contract_address=checksum,
            original_address=checksum,
            symbol=USDC_SYMBOL,
            decimals=USDC_DECIMALS,
            asset=asset,
            is_native_issuance=True,
        )
        session.add(token)
        session.flush()
    return token


def _wallet_topic(address: str) -> str:
    """Topic de dirección indexado: la dirección alineada a 32 bytes."""
    return "0x" + "0" * 24 + address.lower().removeprefix("0x")


def _error_summary(exc: BaseException, endpoint: str) -> str:
    """Tipo y mensaje del error con el endpoint sustituido, sin credenciales, recortado."""
    message = str(exc).replace(endpoint, "<endpoint>") if endpoint else str(exc)
    return redact_text(f"{type(exc).__name__}: {message}")[:ERROR_SUMMARY_LIMIT]


def _notify_committed(callback: Callable[[], None] | None) -> None:
    """Llama al callback de confirmación si existe (uso del llamador; ver CB-08)."""
    if callback is not None:
        callback()


def _batch_ranges(start: int, end: int, size: int) -> Iterator[tuple[int, int]]:
    """Rangos inclusivos de bloques de como máximo ``size`` bloques."""
    for low in range(start, end + 1, size):
        yield low, min(low + size - 1, end)


class _OrTopicsUnsupported(Exception):
    """El proveedor rechaza las listas OR en los topics de eth_getLogs."""


class _RangeLimitExceeded(Exception):
    """El proveedor exige un rango máximo de bloques inferior al configurado."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"Rango máximo de bloques: {limit}")
        self.limit = limit


_RANGE_LIMIT_RE = re.compile(
    r"(?:block range exceeds maximum|ranges over|maximum block range[:\s]+|limited to)\s+(\d+)",
    re.IGNORECASE,
)


def _range_limit_from_error(exc: Exception) -> int | None:
    """Extrae el tope de bloques anunciado por el proveedor, si lo hay."""
    match = _RANGE_LIMIT_RE.search(str(exc))
    return int(match.group(1)) if match else None


def _query_logs(
    rpc: RpcClient,
    *,
    from_block: int,
    to_block: int,
    address: str,
    topics: list[Any],
) -> list[dict[str, Any]]:
    try:
        return rpc.get_logs(
            from_block=from_block,
            to_block=to_block,
            address=address,
            topics=topics,
        )
    except (Web3RPCError, HTTPError) as exc:
        limit = _range_limit_from_error(exc)
        if limit is not None and limit > 0:
            raise _RangeLimitExceeded(limit) from exc
        if is_invalid_params(exc):
            raise _OrTopicsUnsupported from exc
        raise


def _read_batch_combined(
    rpc: RpcClient,
    contract: str,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
) -> tuple[list[tuple[Wallet, str, TransferLog]], int]:
    """Dos consultas con topics OR para todas las carteras propias."""
    candidates: list[tuple[Wallet, str, TransferLog]] = []
    unrecognized = 0
    by_topic = {_wallet_topic(wallet.address): wallet for wallet in wallets}
    own_topics = list(by_topic)

    outgoing_logs = _query_logs(
        rpc,
        from_block=low,
        to_block=high,
        address=contract,
        topics=[TRANSFER_TOPIC, own_topics],
    )
    for log in outgoing_logs:
        decoded = decode_transfer_log(log)
        if decoded is None:
            unrecognized += 1
            continue
        wallet = by_topic.get(_wallet_topic(decoded.from_address))
        if wallet is not None:
            candidates.append((wallet, DIRECTION_OUTGOING, decoded))

    incoming_logs = _query_logs(
        rpc,
        from_block=low,
        to_block=high,
        address=contract,
        topics=[TRANSFER_TOPIC, None, own_topics],
    )
    for log in incoming_logs:
        decoded = decode_transfer_log(log)
        if decoded is None:
            unrecognized += 1
            continue
        # Un envío entre carteras propias ya lo registró la consulta de salientes.
        if decoded.from_address in own_addresses:
            continue
        wallet = by_topic.get(_wallet_topic(decoded.to_address))
        if wallet is not None:
            candidates.append((wallet, DIRECTION_INCOMING, decoded))
    return candidates, unrecognized


def _read_batch_per_wallet(
    rpc: RpcClient,
    contract: str,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
) -> tuple[list[tuple[Wallet, str, TransferLog]], int]:
    """Consulta individual por cartera para proveedores sin soporte de topics OR."""
    candidates: list[tuple[Wallet, str, TransferLog]] = []
    unrecognized = 0
    for wallet in wallets:
        topic = _wallet_topic(wallet.address)
        outgoing_logs = _query_logs(
            rpc,
            from_block=low,
            to_block=high,
            address=contract,
            topics=[TRANSFER_TOPIC, topic],
        )
        for log in outgoing_logs:
            decoded = decode_transfer_log(log)
            if decoded is None:
                unrecognized += 1
                continue
            candidates.append((wallet, DIRECTION_OUTGOING, decoded))

        incoming_logs = _query_logs(
            rpc,
            from_block=low,
            to_block=high,
            address=contract,
            topics=[TRANSFER_TOPIC, None, topic],
        )
        for log in incoming_logs:
            decoded = decode_transfer_log(log)
            if decoded is None:
                unrecognized += 1
                continue
            if decoded.from_address in own_addresses:
                continue
            candidates.append((wallet, DIRECTION_INCOMING, decoded))
    return candidates, unrecognized


def _read_batch(
    rpc: RpcClient,
    contract: str,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
    timestamps: dict[int, int],
) -> tuple[list[tuple[Wallet, str, TransferLog]], int]:
    """Lee y decodifica todos los logs del lote antes de escribir nada.

    Usa topics OR cuando el proveedor los admite y cae a consultas por cartera
    si rechaza los parámetros. Devuelve los candidatos y los logs omitidos por forma.
    """
    if getattr(rpc, "supports_or_topics", True):
        try:
            candidates, unrecognized = _read_batch_combined(
                rpc, contract, wallets, own_addresses, low, high
            )
        except _OrTopicsUnsupported:
            rpc.supports_or_topics = False
            candidates, unrecognized = _read_batch_per_wallet(
                rpc, contract, wallets, own_addresses, low, high
            )
    else:
        candidates, unrecognized = _read_batch_per_wallet(
            rpc, contract, wallets, own_addresses, low, high
        )

    for _, _, decoded in candidates:
        if decoded.block_number not in timestamps:
            timestamps[decoded.block_number] = rpc.block_timestamp(decoded.block_number)
    return candidates, unrecognized


def _write_batch(
    session: Session,
    token: Token,
    chain_id: int,
    latest: int,
    timestamps: dict[int, int],
    candidates: list[tuple[Wallet, str, TransferLog]],
) -> tuple[int, int]:
    """Inserta los candidatos que no existen; devuelve (insertados, omitidos)."""
    inserted = 0
    skipped = 0
    for wallet, direction, decoded in candidates:
        existing = session.scalar(
            select(BlockchainTransaction.id).where(
                BlockchainTransaction.chain_id == chain_id,
                BlockchainTransaction.tx_hash == decoded.tx_hash,
                BlockchainTransaction.log_index == decoded.log_index,
            )
        )
        if existing is not None:
            skipped += 1
            continue
        session.add(
            BlockchainTransaction(
                chain_id=chain_id,
                tx_hash=decoded.tx_hash,
                log_index=decoded.log_index,
                block_number=decoded.block_number,
                block_timestamp=datetime.fromtimestamp(timestamps[decoded.block_number], tz=UTC),
                token_id=token.id,
                asset_id=token.asset_id,
                wallet_id=wallet.id,
                direction=direction,
                from_address=decoded.from_address,
                to_address=decoded.to_address,
                amount=amount_from_raw(decoded.raw_amount, token.decimals),
                confirmation_status=CONFIRMED,
                confirmations=max(latest - decoded.block_number, 0),
                reorged_at=None,
                raw_payload=decoded.raw_payload,
            )
        )
        # autoflush está desactivado: el flush hace visible la fila a la comprobación del
        # siguiente log, también cuando el mismo evento aparece dos veces en el lote.
        session.flush()
        inserted += 1
    session.flush()
    return inserted, skipped


def _record_failure(
    session: Session,
    rpc: RpcClient,
    network_name: str,
    start_block: int | None,
    exc: BaseException,
    checkpoint: dict[str, Any] | None,
    on_batch_committed: Callable[[], None] | None = None,
) -> SyncResult:
    """Registra una ejecución fallida sin lotes escritos y la notifica para confirmarla.

    ``checkpoint`` es el valor que guarda la fila: la red pasa su fecha de inicio y una
    cartera pasa ``None``, para no tocar el punto de control de nadie.
    """
    row = SyncHistory(
        source_type="blockchain",
        provider="json-rpc",
        target=network_name,
        start_block=start_block,
        status="failed",
        checkpoint=checkpoint,
        error_summary=_error_summary(exc, rpc.url),
        started_at=utcnow(),
        finished_at=utcnow(),
    )
    session.add(row)
    session.flush()
    _notify_committed(on_batch_committed)
    return SyncResult(
        status="failed",
        start_block=start_block,
        end_block=None,
        error_summary=row.error_summary,
    )


def _resume_block(session: Session, network_name: str) -> int | None:
    """Último bloque completado según el punto de control más reciente de la red."""
    checkpoints = session.scalars(
        select(SyncHistory.checkpoint)
        .where(
            SyncHistory.source_type == "blockchain",
            SyncHistory.target == network_name,
            SyncHistory.checkpoint.is_not(None),
        )
        .order_by(SyncHistory.id.desc())
    )
    for checkpoint in checkpoints:
        if isinstance(checkpoint, dict) and "last_completed_block" in checkpoint:
            return int(checkpoint["last_completed_block"])
    return None


def sync_chain(
    session: Session,
    settings: Settings,
    rpc: RpcClient,
    chain_id: int,
    on_batch_committed: Callable[[], None] | None = None,
) -> SyncResult:
    """Sincroniza los eventos Transfer del USDC verificado de la red con las carteras propias.

    Reanuda desde el punto de control de la red (``last_completed_block`` + 1) o, si no hay,
    desde ``start_block``. Cada lote completo actualiza el punto de control en la misma
    sesión. Un fallo del RPC deja la ejecución como ``failed`` con ``error_summary``
    saneado y conserva los lotes ya completados. Un error de base de datos no se captura:
    revierte la transacción del llamador.

    ``on_batch_committed`` (opcional) se llama tras cada punto de control, tras un fallo y al
    completar la ejecución, para que el llamador confirme la sesión. Sin callback, el llamador
    decide cuándo confirma y la ejecución es una sola transacción (CB-08).
    """
    network = get_network(chain_id)
    start_date = settings.sync_start_date()
    date_label = _registered_start_date(session, network.name, start_date)

    contracts = contracts_for_chain(chain_id)
    if not contracts:
        raise ValueError(f"Sin contrato USDC verificado para chain_id={chain_id}")
    contract = next(iter(contracts))
    token = ensure_chain_token(session, chain_id, contract)

    wallets = [w for w in seed_default_wallets(session, settings) if w.chain_id == chain_id]
    if not wallets:
        row = SyncHistory(
            source_type="blockchain",
            provider="json-rpc",
            target=network.name,
            status="completed",
            checkpoint={"start_date": date_label},
            started_at=utcnow(),
            finished_at=utcnow(),
        )
        session.add(row)
        session.flush()
        _notify_committed(on_batch_committed)
        return SyncResult(status="completed", start_block=None, end_block=None)

    try:
        latest = rpc.block_number()
    except (RuntimeError, ValueError, HTTPError, Web3RPCError) as exc:
        return _record_failure(
            session,
            rpc,
            network.name,
            None,
            exc,
            {"start_date": date_label},
            on_batch_committed,
        )

    try:
        start_block = resolve_start_block(session, rpc, chain_id, start_date)
    except (RuntimeError, HTTPError, Web3RPCError) as exc:
        return _record_failure(
            session,
            rpc,
            network.name,
            None,
            exc,
            {"start_date": date_label},
            on_batch_committed,
        )

    resume = _resume_block(session, network.name)
    first_block = max(start_block, resume + 1) if resume is not None else start_block

    row = SyncHistory(
        source_type="blockchain",
        provider="json-rpc",
        target=network.name,
        start_block=start_block,
        status="running",
        checkpoint={"start_date": date_label},
        started_at=utcnow(),
    )
    session.add(row)
    session.flush()

    own_addresses = {w.address for w in wallets}
    timestamps: dict[int, int] = {}
    inserted_total = 0
    skipped_total = 0
    last_completed: int | None = resume
    low_cursor = first_block
    try:
        while low_cursor <= latest:
            high = min(low_cursor + rpc.max_block_range - 1, latest)
            try:
                candidates, unrecognized = _read_batch(
                    rpc, contract, wallets, own_addresses, low_cursor, high, timestamps
                )
            except _RangeLimitExceeded as exc:
                if exc.limit >= rpc.max_block_range:
                    raise
                rpc.max_block_range = exc.limit
                continue
            inserted, skipped = _write_batch(
                session, token, chain_id, latest, timestamps, candidates
            )
            inserted_total += inserted
            skipped_total += skipped + unrecognized
            last_completed = high
            row.checkpoint = {
                "start_date": date_label,
                "last_completed_block": high,
            }
            session.flush()
            _notify_committed(on_batch_committed)
            low_cursor = high + 1
    except (RuntimeError, ValueError, HTTPError, Web3RPCError) as exc:
        row.status = "failed"
        row.end_block = last_completed
        row.records_inserted = inserted_total
        row.records_skipped = skipped_total
        row.error_summary = _error_summary(exc, rpc.url)
        row.finished_at = utcnow()
        session.flush()
        _notify_committed(on_batch_committed)
        return SyncResult(
            status="failed",
            start_block=start_block,
            end_block=last_completed,
            records_inserted=inserted_total,
            records_skipped=skipped_total,
            error_summary=row.error_summary,
        )

    row.status = "completed"
    row.end_block = latest
    row.records_inserted = inserted_total
    row.records_skipped = skipped_total
    row.finished_at = utcnow()
    session.flush()
    _notify_committed(on_batch_committed)
    return SyncResult(
        status="completed",
        start_block=start_block,
        end_block=latest,
        records_inserted=inserted_total,
        records_skipped=skipped_total,
    )


def wallet_sync_target(wallet_id: int) -> str:
    """Valor de ``target`` en ``sync_history`` de la sincronización de una cartera propia."""
    return f"wallet:{wallet_id}"


def _own_addresses_of_chain(session: Session, chain_id: int) -> set[str]:
    """Direcciones en minúsculas de todas las carteras propias de la red."""
    return set(
        session.scalars(
            select(Wallet.address).where(
                Wallet.chain_id == chain_id,
                Wallet.is_own_wallet.is_(True),
            )
        ).all()
    )


def sync_wallet(
    session: Session,
    rpc: RpcClient,
    wallet: Wallet,
    on_batch_committed: Callable[[], None] | None = None,
) -> SyncResult:
    """Lee los eventos Transfer del USDC verificado de la red que afectan a una cartera propia.

    Recorre desde el bloque 0, o desde el bloque siguiente a su propio punto de control
    (``wallet:<id>``), hasta el último bloque. Guarda las salidas de la dirección, también
    las dirigidas a otra cartera propia de la red, y las entradas desde direcciones ajenas.
    Una entrada desde otra cartera propia se omite: ya la guarda la cartera de origen como
    ``outgoing``. No toca el punto de control ni el estado de la sincronización de la red.

    Un fallo del RPC deja la ejecución como ``failed`` con ``error_summary`` saneado y
    conserva los lotes ya completados. ``on_batch_committed`` se llama tras cada lote, tras
    un fallo y al cerrar la ejecución, para que el llamador confirme la sesión. Un error de
    base de datos no se captura.
    """
    contracts = contracts_for_chain(wallet.chain_id)
    if not contracts:
        raise ValueError(f"Sin contrato USDC verificado para chain_id={wallet.chain_id}")
    contract = next(iter(contracts))
    token = ensure_chain_token(session, wallet.chain_id, contract)

    target = wallet_sync_target(wallet.id)
    resume = _resume_block(session, target)
    first_block = resume + 1 if resume is not None else 0

    try:
        latest = rpc.block_number()
    except (RuntimeError, ValueError, HTTPError, Web3RPCError) as exc:
        return _record_failure(session, rpc, target, 0, exc, None, on_batch_committed)

    row = SyncHistory(
        source_type="blockchain",
        provider="json-rpc",
        target=target,
        start_block=0,
        status="running",
        checkpoint=None,
        started_at=utcnow(),
    )
    session.add(row)
    session.flush()

    own_addresses = _own_addresses_of_chain(session, wallet.chain_id)
    wallets = [wallet]
    timestamps: dict[int, int] = {}
    inserted_total = 0
    skipped_total = 0
    last_completed: int | None = resume
    low_cursor = first_block
    try:
        while low_cursor <= latest:
            high = min(low_cursor + rpc.max_block_range - 1, latest)
            try:
                candidates, unrecognized = _read_batch(
                    rpc, contract, wallets, own_addresses, low_cursor, high, timestamps
                )
            except _RangeLimitExceeded as exc:
                if exc.limit >= rpc.max_block_range:
                    raise
                rpc.max_block_range = exc.limit
                continue
            inserted, skipped = _write_batch(
                session, token, wallet.chain_id, latest, timestamps, candidates
            )
            inserted_total += inserted
            skipped_total += skipped + unrecognized
            last_completed = high
            row.checkpoint = {"last_completed_block": high}
            session.flush()
            _notify_committed(on_batch_committed)
            low_cursor = high + 1
    except (RuntimeError, ValueError, HTTPError, Web3RPCError, _RangeLimitExceeded) as exc:
        row.status = "failed"
        row.end_block = last_completed
        row.records_inserted = inserted_total
        row.records_skipped = skipped_total
        row.error_summary = _error_summary(exc, rpc.url)
        row.finished_at = utcnow()
        session.flush()
        _notify_committed(on_batch_committed)
        return SyncResult(
            status="failed",
            start_block=0,
            end_block=last_completed,
            records_inserted=inserted_total,
            records_skipped=skipped_total,
            error_summary=row.error_summary,
        )

    row.status = "completed"
    row.end_block = latest
    row.records_inserted = inserted_total
    row.records_skipped = skipped_total
    row.finished_at = utcnow()
    session.flush()
    _notify_committed(on_batch_committed)
    return SyncResult(
        status="completed",
        start_block=0,
        end_block=latest,
        records_inserted=inserted_total,
        records_skipped=skipped_total,
    )


__all__ = [
    "SyncResult",
    "ensure_chain_token",
    "resolve_start_block",
    "sync_chain",
    "sync_wallet",
    "wallet_sync_target",
]
