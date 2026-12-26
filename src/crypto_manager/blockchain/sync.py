"""Sincronización on-chain de solo lectura: fecha de inicio y eventos Transfer por token seguido."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from requests import HTTPError
from sqlalchemy import and_, select
from sqlalchemy.orm import Session
from web3.exceptions import Web3RPCError

from crypto_manager.blockchain.networks import get_network
from crypto_manager.blockchain.rpc import RpcClient, is_invalid_params
from crypto_manager.blockchain.transfers import (
    TRANSFER_TOPIC,
    TransferLog,
    amount_from_raw,
    decode_transfer_log,
)
from crypto_manager.blockchain.wallets import ensure_chain_token
from crypto_manager.config.logging import redact_text
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    BlockchainTransaction,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.models.types import utcnow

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


Candidate = tuple[Wallet, str, TransferLog, Token]
FollowedTokens = dict[int, tuple[Token, list[Wallet]]]


def _followed_tokens(session: Session, chain_id: int) -> FollowedTokens:
    """Tokens de la red que siguen carteras activas, con las carteras que los siguen.

    Solo cuentan las carteras activas con esa red (CB-10). Una cartera sin tokens en la red
    no aparece (CB-09).
    """
    rows = session.execute(
        select(Wallet, Token)
        .join(
            WalletNetwork,
            and_(WalletNetwork.wallet_id == Wallet.id, WalletNetwork.chain_id == chain_id),
        )
        .join(WalletToken, WalletToken.wallet_id == Wallet.id)
        .join(Token, WalletToken.token_id == Token.id)
        .where(Wallet.is_active.is_(True), Token.chain_id == chain_id)
        .order_by(Token.id, Wallet.id)
    ).all()
    followed: FollowedTokens = {}
    for wallet, token in rows:
        followed.setdefault(token.id, (token, []))[1].append(wallet)
    return followed


def _read_batch_combined(
    rpc: RpcClient,
    token: Token,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
) -> tuple[list[Candidate], int]:
    """Dos consultas con topics OR para todas las carteras que siguen el token."""
    candidates: list[Candidate] = []
    unrecognized = 0
    by_topic = {_wallet_topic(wallet.address): wallet for wallet in wallets}
    own_topics = list(by_topic)

    outgoing_logs = _query_logs(
        rpc,
        from_block=low,
        to_block=high,
        address=token.contract_address,
        topics=[TRANSFER_TOPIC, own_topics],
    )
    for log in outgoing_logs:
        decoded = decode_transfer_log(log)
        if decoded is None:
            unrecognized += 1
            continue
        wallet = by_topic.get(_wallet_topic(decoded.from_address))
        if wallet is not None:
            candidates.append((wallet, DIRECTION_OUTGOING, decoded, token))

    incoming_logs = _query_logs(
        rpc,
        from_block=low,
        to_block=high,
        address=token.contract_address,
        topics=[TRANSFER_TOPIC, None, own_topics],
    )
    for log in incoming_logs:
        decoded = decode_transfer_log(log)
        if decoded is None:
            unrecognized += 1
            continue
        # Un envío desde una cartera que sigue el token ya lo registró su consulta de salientes.
        if decoded.from_address in own_addresses:
            continue
        wallet = by_topic.get(_wallet_topic(decoded.to_address))
        if wallet is not None:
            candidates.append((wallet, DIRECTION_INCOMING, decoded, token))
    return candidates, unrecognized


def _read_batch_per_wallet(
    rpc: RpcClient,
    token: Token,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
) -> tuple[list[Candidate], int]:
    """Consulta individual por cartera para proveedores sin soporte de topics OR."""
    candidates: list[Candidate] = []
    unrecognized = 0
    for wallet in wallets:
        topic = _wallet_topic(wallet.address)
        outgoing_logs = _query_logs(
            rpc,
            from_block=low,
            to_block=high,
            address=token.contract_address,
            topics=[TRANSFER_TOPIC, topic],
        )
        for log in outgoing_logs:
            decoded = decode_transfer_log(log)
            if decoded is None:
                unrecognized += 1
                continue
            candidates.append((wallet, DIRECTION_OUTGOING, decoded, token))

        incoming_logs = _query_logs(
            rpc,
            from_block=low,
            to_block=high,
            address=token.contract_address,
            topics=[TRANSFER_TOPIC, None, topic],
        )
        for log in incoming_logs:
            decoded = decode_transfer_log(log)
            if decoded is None:
                unrecognized += 1
                continue
            if decoded.from_address in own_addresses:
                continue
            candidates.append((wallet, DIRECTION_INCOMING, decoded, token))
    return candidates, unrecognized


def _read_batch(
    rpc: RpcClient,
    token: Token,
    wallets: list[Wallet],
    own_addresses: set[str],
    low: int,
    high: int,
    timestamps: dict[int, int],
) -> tuple[list[Candidate], int]:
    """Lee y decodifica los logs de un token en el lote antes de escribir nada.

    ``wallets`` son las carteras que siguen el token y ``own_addresses`` las direcciones
    cuyos envíos ya registra su consulta de salientes. Usa topics OR cuando el proveedor los
    admite y cae a consultas por cartera si los rechaza.
    """
    if getattr(rpc, "supports_or_topics", True):
        try:
            candidates, unrecognized = _read_batch_combined(
                rpc, token, wallets, own_addresses, low, high
            )
        except _OrTopicsUnsupported:
            rpc.supports_or_topics = False
            candidates, unrecognized = _read_batch_per_wallet(
                rpc, token, wallets, own_addresses, low, high
            )
    else:
        candidates, unrecognized = _read_batch_per_wallet(
            rpc, token, wallets, own_addresses, low, high
        )

    for _, _, decoded, _ in candidates:
        if decoded.block_number not in timestamps:
            timestamps[decoded.block_number] = rpc.block_timestamp(decoded.block_number)
    return candidates, unrecognized


def _write_batch(
    session: Session,
    latest: int,
    timestamps: dict[int, int],
    candidates: list[Candidate],
) -> tuple[int, int]:
    """Inserta los candidatos que no existen; devuelve (insertados, omitidos)."""
    inserted = 0
    skipped = 0
    for wallet, direction, decoded, token in candidates:
        existing = session.scalar(
            select(BlockchainTransaction.id).where(
                BlockchainTransaction.chain_id == token.chain_id,
                BlockchainTransaction.tx_hash == decoded.tx_hash,
                BlockchainTransaction.log_index == decoded.log_index,
            )
        )
        if existing is not None:
            skipped += 1
            continue
        session.add(
            BlockchainTransaction(
                chain_id=token.chain_id,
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
    target: str,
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
        target=target,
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


def _resume_block(session: Session, target: str) -> int | None:
    """Último bloque completado según el punto de control más reciente del destino."""
    checkpoints = session.scalars(
        select(SyncHistory.checkpoint)
        .where(
            SyncHistory.source_type == "blockchain",
            SyncHistory.target == target,
            SyncHistory.checkpoint.is_not(None),
        )
        .order_by(SyncHistory.id.desc())
    )
    for checkpoint in checkpoints:
        if isinstance(checkpoint, dict) and "last_completed_block" in checkpoint:
            return int(checkpoint["last_completed_block"])
    return None


def _record_completed_without_tokens(
    session: Session,
    target: str,
    checkpoint: dict[str, Any] | None,
    on_batch_committed: Callable[[], None] | None,
) -> SyncResult:
    """Sin tokens seguidos no hay nada que leer: queda ``completed`` sin llamar al RPC (CB-09)."""
    row = SyncHistory(
        source_type="blockchain",
        provider="json-rpc",
        target=target,
        status="completed",
        checkpoint=checkpoint,
        started_at=utcnow(),
        finished_at=utcnow(),
    )
    session.add(row)
    session.flush()
    _notify_committed(on_batch_committed)
    return SyncResult(status="completed", start_block=None, end_block=None)


def sync_chain(
    session: Session,
    settings: Settings,
    rpc: RpcClient,
    chain_id: int,
    on_batch_committed: Callable[[], None] | None = None,
) -> SyncResult:
    """Sincroniza los eventos Transfer de los tokens que siguen las carteras activas de la red.

    Cada lote lee cada token seguido en la red y guarda solo los movimientos de las carteras
    que lo siguen. Reanuda desde el punto de control de la red (``last_completed_block`` + 1)
    o, si no hay, desde ``start_block``. Sin tokens seguidos, registra ``completed`` sin
    llamar al RPC. Un fallo del RPC deja la ejecución como ``failed`` con ``error_summary``
    saneado y conserva los lotes ya completados. Un error de base de datos no se captura.

    ``on_batch_committed`` (opcional) se llama tras cada punto de control, tras un fallo y al
    completar la ejecución, para que el llamador confirme la sesión.
    """
    network = get_network(chain_id)
    start_date = settings.sync_start_date()
    date_label = _registered_start_date(session, network.name, start_date)

    followed = _followed_tokens(session, chain_id)
    if not followed:
        return _record_completed_without_tokens(
            session,
            network.name,
            {"start_date": date_label},
            on_batch_committed,
        )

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

    timestamps: dict[int, int] = {}
    inserted_total = 0
    skipped_total = 0
    last_completed: int | None = resume
    low_cursor = first_block
    try:
        while low_cursor <= latest:
            high = min(low_cursor + rpc.max_block_range - 1, latest)
            candidates: list[Candidate] = []
            unrecognized_total = 0
            try:
                for token, followers in followed.values():
                    own = {wallet.address for wallet in followers}
                    found, unrecognized = _read_batch(
                        rpc, token, followers, own, low_cursor, high, timestamps
                    )
                    candidates.extend(found)
                    unrecognized_total += unrecognized
            except _RangeLimitExceeded as exc:
                if exc.limit >= rpc.max_block_range:
                    raise
                rpc.max_block_range = exc.limit
                continue
            inserted, skipped = _write_batch(session, latest, timestamps, candidates)
            inserted_total += inserted
            skipped_total += skipped + unrecognized_total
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


def wallet_sync_target(wallet_id: int, chain_id: int) -> str:
    """Valor de ``target`` en ``sync_history`` de la sincronización de una cartera en una red."""
    return f"wallet:{wallet_id}:{chain_id}"


def sync_wallet(
    session: Session,
    rpc: RpcClient,
    wallet: Wallet,
    chain_id: int,
    on_batch_committed: Callable[[], None] | None = None,
) -> SyncResult:
    """Lee los Transfer de los tokens que sigue la cartera en una red y guarda sus movimientos.

    Recorre desde el bloque 0, o desde el bloque siguiente a su punto de control propio
    (``wallet:<id>:<chain_id>``), hasta el último bloque. Guarda las salidas de la cartera y
    las entradas desde direcciones que no siguen ese token; una entrada desde otra cartera
    que lo sigue se omite, porque la consulta de salientes de esa cartera ya la guarda. No
    toca el punto de control ni el estado de la sincronización de la red. Sin tokens
    seguidos, registra ``completed`` sin llamar al RPC.
    """
    target = wallet_sync_target(wallet.id, chain_id)
    followed = {
        token_id: (token, followers)
        for token_id, (token, followers) in _followed_tokens(session, chain_id).items()
        if any(follower.id == wallet.id for follower in followers)
    }
    if not followed:
        return _record_completed_without_tokens(session, target, None, on_batch_committed)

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

    timestamps: dict[int, int] = {}
    inserted_total = 0
    skipped_total = 0
    last_completed: int | None = resume
    low_cursor = first_block
    try:
        while low_cursor <= latest:
            high = min(low_cursor + rpc.max_block_range - 1, latest)
            candidates: list[Candidate] = []
            unrecognized_total = 0
            try:
                for token, followers in followed.values():
                    own = {follower.address for follower in followers}
                    found, unrecognized = _read_batch(
                        rpc, token, [wallet], own, low_cursor, high, timestamps
                    )
                    candidates.extend(found)
                    unrecognized_total += unrecognized
            except _RangeLimitExceeded as exc:
                if exc.limit >= rpc.max_block_range:
                    raise
                rpc.max_block_range = exc.limit
                continue
            inserted, skipped = _write_batch(session, latest, timestamps, candidates)
            inserted_total += inserted
            skipped_total += skipped + unrecognized_total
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
