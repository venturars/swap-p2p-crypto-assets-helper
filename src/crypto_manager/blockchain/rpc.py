"""Cliente RPC de solo lectura con límites de tasa y reintentos configurables."""

from __future__ import annotations

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from crypto_manager.blockchain.networks import NetworkConfig
from crypto_manager.config.logging import redact_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    """Backoff exponencial con jitter para errores transitorios de red."""

    max_attempts: int = 6
    base_delay: float = 0.5
    max_delay: float = 16.0
    jitter_ratio: float = 0.2

    def delay_for(self, attempt: int) -> float:
        """Retardo antes del reintento ``attempt`` (1-based), con jitter."""
        capped = min(self.max_delay, self.base_delay * (2 ** max(0, attempt - 1)))
        jitter = random.uniform(0.0, self.jitter_ratio * capped) if self.jitter_ratio else 0.0
        return capped + jitter


class RateLimiter:
    """Token bucket por endpoint, sin dependencias externas."""

    def __init__(self, max_calls: int = 5, period: float = 1.0) -> None:
        if max_calls <= 0 or period <= 0:
            raise ValueError("max_calls y period deben ser positivos")
        self.max_calls = max_calls
        self.period = period
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def acquire(self, endpoint: str) -> None:
        """Bloquea hasta que haya capacidad para una llamada al endpoint."""
        while True:
            with self._lock:
                now = time.monotonic()
                tokens, last = self._buckets.get(endpoint, (float(self.max_calls), now))
                refilled = min(
                    float(self.max_calls),
                    tokens + (now - last) * (self.max_calls / self.period),
                )
                if refilled >= 1.0:
                    self._buckets[endpoint] = (refilled - 1.0, now)
                    return
                wait = (1.0 - refilled) * (self.period / self.max_calls)
            time.sleep(max(wait, 0.001))


def is_invalid_params(exc: Exception) -> bool:
    """Indica si el proveedor rechazó los parámetros de forma determinista (-32602 o HTTP 400)."""
    from requests import HTTPError
    from web3.exceptions import Web3RPCError

    if isinstance(exc, HTTPError):
        return exc.response is not None and exc.response.status_code == 400
    if isinstance(exc, Web3RPCError) and exc.args:
        payload = str(exc.args[0])
        return "-32602" in payload or "invalid params" in payload.lower()
    return False


_DETERMINISTIC_RPC_MARKERS = (
    "limit exceeded",
    "too many results",
    "query returned more than",
    "pruned history unavailable",
    "missing trie node",
    "historical state unavailable",
    "earliest available",
)


def _is_retryable(exc: Exception) -> bool:
    """Separa fallos de red o limitación temporal de errores deterministas de RPC."""
    from requests import HTTPError
    from web3.exceptions import ExtraDataLengthError, Web3RPCError, Web3ValidationError

    if isinstance(
        exc, (ExtraDataLengthError, Web3ValidationError, ValueError)
    ) or is_invalid_params(exc):
        return False
    if isinstance(exc, Web3RPCError) and exc.args:
        payload = str(exc.args[0]).lower()
        if any(marker in payload for marker in _DETERMINISTIC_RPC_MARKERS):
            return False
    if isinstance(exc, HTTPError):
        response = exc.response
        status = response.status_code if response is not None else None
        return status is None or status == 429 or status >= 500
    return True


@dataclass
class RpcClient:
    """Cliente de lectura para ``eth_chainId``, ``eth_blockNumber`` y ``eth_getLogs``.

    No firma transacciones ni envía llamadas de escritura. Los límites de rango
    de bloques y de tasa son configurables para no asumir límites del proveedor.
    """

    network: NetworkConfig
    rpc_url: str
    rate_limiter: RateLimiter = field(default_factory=RateLimiter)
    retry_policy: RetryPolicy = field(default_factory=RetryPolicy)
    request_timeout: int = 30
    max_block_range: int = 10000
    _w3: Any = field(default=None, init=False, repr=False)
    _verified_chain_id: int | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        if not self.rpc_url or not self.rpc_url.strip():
            raise ValueError("RPC no configurado para la red")

    @property
    def url(self) -> str:
        return self.rpc_url

    @property
    def w3(self) -> Any:
        if self._w3 is None:
            from web3 import Web3

            self._w3 = Web3(
                Web3.HTTPProvider(self.url, request_kwargs={"timeout": self.request_timeout})
            )
            # Sin dato PoA en el catálogo: el middleware remapea extraData en cadenas PoA
            # (Polygon, BNB, ...) y no altera los campos que lee la aplicación.
            from web3.middleware import ExtraDataToPOAMiddleware

            self._w3.middleware_onion.inject(ExtraDataToPOAMiddleware, layer=0)
        return self._w3

    def _read(self, method: str, *args: Any, **kwargs: Any) -> Any:
        """Ejecuta una llamada de solo lectura con rate limit y reintentos."""
        self.rate_limiter.acquire(self.url)
        last_error: Exception | None = None
        for attempt in range(1, self.retry_policy.max_attempts + 1):
            try:
                return method(*args, **kwargs)
            except Exception as exc:  # errores transitorios de HTTP/RPC
                if not _is_retryable(exc):
                    raise
                last_error = exc
                if attempt >= self.retry_policy.max_attempts:
                    break
                delay = self.retry_policy.delay_for(attempt)
                logger.warning(
                    "RPC transitorio (%s) en intento %s; reintento en %.2fs",
                    type(exc).__name__,
                    attempt,
                    delay,
                )
                time.sleep(delay)
        cause = redact_text(str(last_error)).replace(self.url, "<endpoint>")
        raise RuntimeError(
            f"Fallo RPC tras {self.retry_policy.max_attempts} intentos: {cause[:300]}"
        ) from last_error

    def chain_id(self, *, verify: bool = True) -> int:
        """Devuelve eth_chainId y comprueba una sola vez que coincide con la red."""
        if self._verified_chain_id is not None:
            return self._verified_chain_id
        chain_id = int(self._read(lambda: self.w3.eth.chain_id))
        if verify and chain_id != self.network.chain_id:
            raise ValueError(f"RPC devolvió chain_id={chain_id}, esperado {self.network.chain_id}")
        if verify:
            self._verified_chain_id = chain_id
        return chain_id

    def block_number(self) -> int:
        """Devuelve eth_blockNumber."""
        self.chain_id(verify=True)
        return int(self._read(lambda: self.w3.eth.block_number))

    def block_timestamp(self, number: int) -> int:
        """Devuelve el timestamp UTC (segundos) del bloque ``number`` con eth_getBlockByNumber."""
        self.chain_id(verify=True)

        def _fetch_block() -> Any:
            from web3.exceptions import BlockNotFound

            try:
                return self.w3.eth.get_block(number)
            except BlockNotFound:
                return None

        block = self._read(_fetch_block)
        if block is None:
            raise ValueError(f"Bloque {number} no existe en chain_id={self.network.chain_id}")
        return int(block["timestamp"])

    def get_logs(
        self,
        *,
        from_block: int,
        to_block: int | str = "latest",
        address: str | list[str] | None = None,
        topics: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Ejecuta eth_getLogs con validación del rango solicitado."""
        self.chain_id(verify=True)
        if isinstance(to_block, int):
            if from_block > to_block:
                raise ValueError("from_block no puede ser mayor que to_block")
            if to_block - from_block + 1 > self.max_block_range:
                raise ValueError(
                    f"Rango de bloques superior a max_block_range={self.max_block_range}"
                )
        filter_params: dict[str, Any] = {"fromBlock": from_block, "toBlock": to_block}
        if address is not None:
            filter_params["address"] = address
        if topics is not None:
            filter_params["topics"] = topics
        logs = self._read(lambda: self.w3.eth.get_logs(filter_params))
        return [dict(log) if not isinstance(log, dict) else log for log in logs]


PROBE_MESSAGE_LIMIT = 300


@dataclass(frozen=True)
class ProbeResult:
    """Resultado de la prueba de solo lectura de un endpoint: conectividad y chain_id."""

    ok: bool
    remote_chain_id: int | None
    matches: bool
    message: str


def probe_endpoint(network: NetworkConfig, url: str, timeout: float = 5.0) -> ProbeResult:
    """Llama una sola vez a ``eth_chainId`` del endpoint, sin reintentos ni escrituras.

    ``ok`` indica que el endpoint respondió; ``matches``, que su chain_id es el de la red.
    El mensaje sustituye la URL por ``<endpoint>`` y pasa por ``redact_text``.
    """
    from web3 import Web3

    try:
        w3 = Web3(Web3.HTTPProvider(url, request_kwargs={"timeout": timeout}))
        remote = int(w3.eth.chain_id)
    except Exception as exc:  # cualquier fallo de red o de protocolo se informa sin detalle
        cause = redact_text(str(exc)).replace(url, "<endpoint>")
        message = f"Sin respuesta válida del endpoint ({type(exc).__name__}): {cause}"
        return ProbeResult(False, None, False, message[:PROBE_MESSAGE_LIMIT])
    if remote == network.chain_id:
        message = "Conectividad correcta y chain_id coincide."
    else:
        message = f"El chain_id remoto {remote} no coincide con el de la red {network.chain_id}."
    return ProbeResult(True, remote, remote == network.chain_id, message)
