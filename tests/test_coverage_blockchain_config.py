"""Cobertura de ramas de RPC, configuración, logging, ciclo de plan y sesiones."""

from __future__ import annotations

import logging
from collections import UserDict
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from requests import HTTPError, Response
from sqlalchemy import inspect
from web3.exceptions import ExtraDataLengthError

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.networks import NetworkConfig
from crypto_manager.blockchain.rpc import RateLimiter, RetryPolicy, RpcClient
from crypto_manager.config import get_settings
from crypto_manager.config.logging import RedactingFilter, configure_logging
from crypto_manager.config.plan_lifecycle import (
    STATUS_REL_PATH,
    all_phases_completed,
    cleanup_completed_plan,
)
from crypto_manager.config.settings import Settings, reload_settings, rpc_url_for
from crypto_manager.database import session as session_module
from crypto_manager.database.session import _sqlite_file_path, init_db, session_scope

RPC_URL = "https://rpc.test"
NET_BASE = NetworkConfig(
    chain_id=8453,
    name="base",
    rpc_url="https://mainnet.base.org",
    explorer="https://basescan.org",
)
NET_POLYGON = NetworkConfig(
    chain_id=137,
    name="polygon",
    rpc_url="https://polygon.drpc.org",
    explorer="https://polygonscan.com",
)


def test_retry_policy_calcula_retardo_con_tope_y_jitter(monkeypatch: pytest.MonkeyPatch) -> None:
    """El backoff se topa con max_delay y añade jitter solo si está configurado."""
    policy = RetryPolicy(max_attempts=4, base_delay=0.5, max_delay=2.0, jitter_ratio=0.0)
    assert policy.delay_for(1) == 0.5
    assert policy.delay_for(2) == 1.0
    assert policy.delay_for(6) == 2.0

    jittered = RetryPolicy(base_delay=0.5, max_delay=2.0, jitter_ratio=0.2)
    monkeypatch.setattr(rpc_module.random, "uniform", lambda low, high: high / 2)
    assert jittered.delay_for(1) == pytest.approx(0.55)


def test_rate_limiter_valida_parametros_y_espera_cuando_agota_tokens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El token bucket rechaza parámetros no positivos y bloquea hasta recargar."""
    with pytest.raises(ValueError, match="positivos"):
        RateLimiter(max_calls=0)
    with pytest.raises(ValueError, match="positivos"):
        RateLimiter(period=0.0)

    now = 0.0
    sleeps: list[float] = []

    def monotonic() -> float:
        return now

    def sleep(seconds: float) -> None:
        nonlocal now
        sleeps.append(seconds)
        now += seconds

    monkeypatch.setattr(rpc_module.time, "monotonic", monotonic)
    monkeypatch.setattr(rpc_module.time, "sleep", sleep)

    limiter = RateLimiter(max_calls=1, period=1.0)
    limiter.acquire("https://rpc.example")
    assert sleeps == []

    now = 0.2
    limiter.acquire("https://rpc.example")
    assert sleeps == [pytest.approx(0.8)]
    assert now == pytest.approx(1.0)


def test_rpc_client_url_y_creacion_diferida_de_w3(monkeypatch: pytest.MonkeyPatch) -> None:
    """La URL es la que recibe el cliente y Web3 se construye una sola vez con timeout."""
    client = RpcClient(network=NET_BASE, rpc_url="https://rpc.local", request_timeout=12)
    assert client.url == "https://rpc.local"

    web3_cls = MagicMock(name="Web3")
    provider = MagicMock(name="HTTPProvider")
    web3_cls.HTTPProvider.return_value = provider
    monkeypatch.setattr("web3.Web3", web3_cls)

    first = client.w3
    assert first is web3_cls.return_value
    assert client.w3 is first
    web3_cls.HTTPProvider.assert_called_once_with(
        "https://rpc.local", request_kwargs={"timeout": 12}
    )


def test_rpc_client_sin_url_falla_de_forma_explicita() -> None:
    """Sin URL no hay valor por defecto: el cliente se niega a crearse."""
    with pytest.raises(ValueError, match="RPC no configurado para la red"):
        RpcClient(network=NET_BASE, rpc_url="")
    with pytest.raises(ValueError, match="RPC no configurado para la red"):
        RpcClient(network=NET_BASE, rpc_url="   ")


def test_rpc_url_for_lee_campos_del_ajuste_y_variables_de_entorno(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La URL sale del campo de Settings si existe, o del entorno; si no hay, None."""
    assert rpc_url_for("BASE_RPC_URL", settings) == "https://mainnet.base.org"
    monkeypatch.setenv("OPTIMISM_RPC_URL", "https://opt.local")
    assert rpc_url_for("OPTIMISM_RPC_URL", settings) == "https://opt.local"
    assert rpc_url_for("NO_DEFINIDA_RPC_URL", settings) is None


def test_rpc_client_inyecta_middleware_poa_sin_configuracion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El middleware PoA se inyecta siempre, sin campo PoA en el catálogo."""
    from web3.middleware import ExtraDataToPOAMiddleware

    web3_cls = MagicMock(name="Web3")
    monkeypatch.setattr("web3.Web3", web3_cls)
    for network in (NET_BASE, NET_POLYGON):
        web3_cls.return_value.middleware_onion.inject.reset_mock()
        client = RpcClient(rpc_url=RPC_URL, network=network)
        _ = client.w3
        web3_cls.return_value.middleware_onion.inject.assert_called_once_with(
            ExtraDataToPOAMiddleware, layer=0
        )


def test_rpc_client_no_reintenta_errores_deterministas(monkeypatch: pytest.MonkeyPatch) -> None:
    """Un error de extraData o HTTP 4xx no se reintenta; 429 y 5xx sí."""
    monkeypatch.setattr(rpc_module.time, "sleep", lambda _seconds: None)
    client = RpcClient(rpc_url=RPC_URL, network=NET_BASE, rate_limiter=MagicMock())
    attempts = {"count": 0}

    def extra_data_error() -> None:
        attempts["count"] += 1
        raise ExtraDataLengthError("extraData demasiado largo")

    with pytest.raises(ExtraDataLengthError):
        client._read(extra_data_error)
    assert attempts["count"] == 1

    def http_error(status: int) -> None:
        response = Response()
        response.status_code = status
        raise HTTPError(response=response)

    with pytest.raises(HTTPError):
        client._read(lambda: http_error(403))

    from web3.exceptions import Web3RPCError

    for payload in (
        {"code": -32602, "message": "invalid params"},
        "{'code': -32602, 'message': 'invalid params'}",
    ):

        def invalid_params(value: object = payload) -> None:
            raise Web3RPCError(value)  # type: ignore[arg-type]

        with pytest.raises(Web3RPCError):
            client._read(invalid_params)

    monkeypatch.setattr(
        client,
        "retry_policy",
        RetryPolicy(max_attempts=3, base_delay=0.01, jitter_ratio=0.0),
    )
    transient = {"count": 0}

    def flaky_429() -> str:
        transient["count"] += 1
        if transient["count"] < 2:
            http_error(429)
        return "ok"

    assert client._read(flaky_429) == "ok"
    assert transient["count"] == 2


def test_rpc_client_verifica_chain_id_una_sola_vez() -> None:
    """La verificación de chain_id se cachea por cliente para no duplicar llamadas."""
    network = NET_BASE
    w3 = MagicMock()
    w3.eth.chain_id = network.chain_id
    w3.eth.block_number = 42
    client = RpcClient(rpc_url=RPC_URL, network=network, rate_limiter=MagicMock())
    client._w3 = w3

    original_read = client._read
    reads = {"count": 0}

    def counted_read(*args: object, **kwargs: object) -> object:
        reads["count"] += 1
        return original_read(*args, **kwargs)

    client._read = counted_read  # type: ignore[method-assign]

    assert client.block_number() == 42
    assert client.block_number() == 42
    assert reads["count"] == 3  # chain_id + block_number, luego solo block_number


def test_rpc_client_read_reintenta_y_agota_intentos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Las llamadas de lectura reintentan errores transitorios y elevan el último."""
    monkeypatch.setattr(rpc_module.time, "sleep", lambda _seconds: None)
    limiter = MagicMock()
    client = RpcClient(
        rpc_url=RPC_URL,
        network=NET_BASE,
        rate_limiter=limiter,
        retry_policy=RetryPolicy(max_attempts=3, base_delay=0.01, jitter_ratio=0.0),
    )
    attempts = {"count": 0}

    def flaky(value: int, *, factor: int) -> int:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise ConnectionError("timeout transitorio")
        return value * factor

    assert client._read(flaky, 7, factor=2) == 14
    assert attempts["count"] == 3
    limiter.acquire.assert_called_once_with(client.url)

    def always_fails() -> None:
        raise ConnectionError("sin red")

    with pytest.raises(RuntimeError, match="Fallo RPC tras 3 intentos") as excinfo:
        client._read(always_fails)
    assert isinstance(excinfo.value.__cause__, ConnectionError)
    assert limiter.acquire.call_args_list == [call(client.url), call(client.url)]


def test_rpc_client_chain_id_y_block_number() -> None:
    """chain_id verifica la red salvo petición explícita y block_number la comprueba."""
    network = NET_BASE
    w3 = MagicMock()
    w3.eth.chain_id = 999
    w3.eth.block_number = 12345
    client = RpcClient(
        rpc_url=RPC_URL,
        network=network,
        rate_limiter=MagicMock(),
        retry_policy=RetryPolicy(max_attempts=1),
    )
    client._w3 = w3

    assert client.chain_id(verify=False) == 999
    with pytest.raises(ValueError, match="chain_id=999"):
        client.chain_id()

    w3.eth.chain_id = network.chain_id
    assert client.chain_id() == network.chain_id
    assert client.block_number() == 12345


def test_rpc_client_get_logs_valida_rango_y_normaliza_registros() -> None:
    """get_logs valida límites de bloques y convierte registros no nativos a dict."""
    network = NET_BASE
    w3 = MagicMock()
    w3.eth.chain_id = network.chain_id
    w3.eth.get_logs.return_value = [{"address": "0xabc"}, UserDict({"blockNumber": 7})]
    client = RpcClient(
        rpc_url=RPC_URL,
        network=network,
        rate_limiter=MagicMock(),
        retry_policy=RetryPolicy(max_attempts=1),
        max_block_range=10,
    )
    client._w3 = w3

    with pytest.raises(ValueError, match="from_block"):
        client.get_logs(from_block=20, to_block=10)
    with pytest.raises(ValueError, match="max_block_range"):
        client.get_logs(from_block=1, to_block=20)

    logs = client.get_logs(from_block=1, to_block=5, address="0xabc", topics=["0x1"])
    assert logs == [{"address": "0xabc"}, {"blockNumber": 7}]
    assert w3.eth.get_logs.call_args.args[0] == {
        "fromBlock": 1,
        "toBlock": 5,
        "address": "0xabc",
        "topics": ["0x1"],
    }

    assert client.get_logs(from_block=1) == logs
    assert w3.eth.get_logs.call_args.args[0] == {"fromBlock": 1, "toBlock": "latest"}


def test_redacting_filter_redacta_args_en_diccionario_y_tupla() -> None:
    """Los argumentos de logging se redactan tanto por clave como por posición."""
    token = "sk-" + "A" * 20
    record_dict = logging.LogRecord(
        "crypto_manager.test",
        logging.INFO,
        __file__,
        1,
        "clave=%(clave)s",
        ({"clave": f"api_key={token}"},),
        None,
    )
    assert RedactingFilter().filter(record_dict) is True
    assert token not in record_dict.getMessage()
    assert record_dict.args == {"clave": "api_key=***"}

    record_tuple = logging.LogRecord(
        "crypto_manager.test",
        logging.INFO,
        __file__,
        1,
        "a=%s b=%s",
        ("password=hunter2", "Bearer abcdefgh12345678"),
        None,
    )
    assert RedactingFilter().filter(record_tuple) is True
    assert record_tuple.args == ("password=***", "***")
    assert "hunter2" not in record_tuple.getMessage()


def test_configure_logging_crea_handler_cuando_root_no_tiene(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sin handlers en root se añade uno con formato y filtro de redacción."""
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "filters", [])
    monkeypatch.setattr(root, "level", logging.WARNING)

    assert configure_logging("DEBUG").name == "crypto_manager"
    assert root.level == logging.DEBUG
    assert any(isinstance(f, RedactingFilter) for f in root.filters)
    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0], logging.StreamHandler)
    assert any(isinstance(f, RedactingFilter) for f in root.handlers[0].filters)
    assert root.handlers[0].formatter is not None


def test_configure_logging_no_duplica_filtros_y_añade_a_handlers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Los filtros existentes se conservan y se añaden solo a los handlers que faltan."""
    root = logging.getLogger()
    root_filter = RedactingFilter()
    handler_with_filter = logging.NullHandler()
    handler_with_filter.addFilter(RedactingFilter())
    handler_without_filter = logging.NullHandler()
    monkeypatch.setattr(root, "handlers", [handler_with_filter, handler_without_filter])
    monkeypatch.setattr(root, "filters", [root_filter])
    monkeypatch.setattr(root, "level", logging.INFO)

    configure_logging("nivel_no_reconocido")
    assert root.level == logging.INFO
    assert list(root.filters) == [root_filter]
    assert len(root.handlers) == 2
    assert len(handler_with_filter.filters) == 1
    assert any(isinstance(f, RedactingFilter) for f in handler_without_filter.filters)


def test_ensure_directories_ignora_fallo_de_chmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Un sistema sin chmod POSIX no impide crear los directorios locales."""
    cfg = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'data' / 'app.db'}",
        documents_dir=tmp_path / "docs",
        backup_dir=tmp_path / "backups",
    )
    monkeypatch.setattr(Path, "chmod", MagicMock(side_effect=OSError("sin chmod")))

    cfg.ensure_directories()
    assert cfg.documents_dir.is_dir()
    assert cfg.backup_dir.is_dir()
    assert cfg.sqlite_path() is not None
    assert cfg.sqlite_path().parent.is_dir()


def test_ensure_directories_ignora_fallo_de_chmod_en_fichero_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """El chmod del fichero SQLite también tolera errores del sistema."""
    db_path = tmp_path / "data" / "app.db"
    cfg = Settings(
        _env_file=None,
        database_url=f"sqlite:///{db_path}",
        documents_dir=tmp_path / "docs",
        backup_dir=tmp_path / "backups",
    )
    cfg.ensure_directories()
    db_path.write_bytes(b"")

    real_chmod = Path.chmod

    def chmod_selectivo(path: Path, mode: int) -> None:
        if path.is_file():
            raise OSError("sin chmod en fichero")
        real_chmod(path, mode)

    monkeypatch.setattr(Path, "chmod", chmod_selectivo)
    cfg.ensure_directories()
    assert cfg.documents_dir.is_dir()
    assert db_path.is_file()


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://localhost/db", None),
        ("sqlite:///:memory:", Path(":memory:")),
        ("sqlite:///./data/app.db", Path(__file__).resolve().parents[1] / "data" / "app.db"),
        ("sqlite:////var/tmp/app.db", Path("/var/tmp/app.db")),
    ],
)
def test_sqlite_path_interpreta_esquemas(
    url: str, expected: Path | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sqlite_path distingue entre backend no SQLite, memoria, ruta relativa y absoluta."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings(_env_file=None, database_url=url).sqlite_path() == expected


def test_to_display_y_reload_settings(settings: Settings) -> None:
    """to_display delega en display_dt y reload_settings descarta la caché."""
    assert settings.to_display(datetime(2026, 7, 15, 10, 30, tzinfo=UTC)).hour == 12
    try:
        reloaded = reload_settings()
        assert reloaded.log_level == settings.log_level
        assert get_settings() is reloaded
    finally:
        get_settings.cache_clear()


def test_all_phases_completed_falso_cuando_faltan_filas() -> None:
    """Sin filas para todas las fases planificadas no se da el plan por terminado."""
    status = "| 1 · Fase 1 | **Implementada** | Detalle |\n"
    assert all_phases_completed(status) is False


def test_cleanup_completed_plan_sin_fichero_de_estado(tmp_path: Path) -> None:
    """Sin docs/status.md la retirada del plan es una operación nula."""
    assert not (tmp_path / STATUS_REL_PATH).is_file()
    assert cleanup_completed_plan(tmp_path) is False


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql://localhost/db", None),
        ("sqlite:///:memory:", Path(":memory:")),
        ("sqlite:///./data/app.db", Path("data/app.db")),
        ("sqlite:////var/tmp/app.db?mode=rwc#frag", Path("/var/tmp/app.db")),
    ],
)
def test_sqlite_file_path_interpreta_esquemas(url: str, expected: Path | None) -> None:
    """El motor deduce la ruta SQLite y devuelve None para otros backend."""
    assert _sqlite_file_path(url) == expected


def test_session_scope_confirma_y_revierte(monkeypatch: pytest.MonkeyPatch) -> None:
    """El contexto confirma al salir sin error y revierte ante una excepción."""
    committed, rolled = MagicMock(name="committed"), MagicMock(name="rolled")
    monkeypatch.setattr(session_module, "SessionLocal", MagicMock(side_effect=[committed, rolled]))

    with session_scope() as session:
        assert session is committed
    committed.commit.assert_called_once()
    committed.rollback.assert_not_called()
    committed.close.assert_called_once()

    with pytest.raises(RuntimeError, match="fallo"):
        with session_scope() as session:
            assert session is rolled
            raise RuntimeError("fallo")
    rolled.rollback.assert_called_once()
    rolled.commit.assert_not_called()
    rolled.close.assert_called_once()


def test_init_db_crea_esquema_en_la_base_configurada(settings: Settings) -> None:
    """init_db delega en ensure_schema y deja creadas las tablas en tmp_path."""
    engine = init_db()
    assert engine is session_module.get_engine()
    assert inspect(engine).has_table("wallets")
    assert settings.sqlite_path() is not None
    assert settings.sqlite_path().is_file()


def test_settings_sin_variables_de_siembra(monkeypatch: pytest.MonkeyPatch) -> None:
    """Escenario 3 y RNF-03: un .env antiguo con las variables de siembra no rompe la configuración."""
    monkeypatch.setenv("OWN_WALLET_ADDRESSES", "0x1111111111111111111111111111111111111111")
    monkeypatch.setenv("INITIAL_CHAIN_IDS", "8453")

    cfg = Settings(_env_file=None)

    for retirado in ("own_wallet_addresses", "initial_chain_ids", "wallet_addresses", "chain_ids"):
        assert not hasattr(cfg, retirado), retirado
