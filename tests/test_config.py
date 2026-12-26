"""Configuración local, constantes de red y redacción de secretos en logs."""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from crypto_manager.blockchain.networks import EXCLUDED_CONTRACTS, validate_contract
from crypto_manager.config.constants import (
    CHAIN_BASE,
    CHAIN_POLYGON,
    VERIFIED_CONTRACTS,
)
from crypto_manager.config.logging import RedactingFilter, redact_text
from crypto_manager.config.settings import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_ENV_VARS = (
    "APP_ENV",
    "DATABASE_URL",
    "DOCUMENTS_DIR",
    "BACKUP_DIR",
    "BASE_RPC_URL",
    "POLYGON_RPC_URL",
    "SYNC_ON_STARTUP",
    "LOG_LEVEL",
)


def test_env_example_existe_y_no_contiene_secretos() -> None:
    example = REPO_ROOT / ".env.example"
    assert example.is_file()
    content = example.read_text(encoding="utf-8")
    declared = {
        line.split("=", 1)[0].strip()
        for line in content.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    }
    assert set(REQUIRED_ENV_VARS) <= declared
    assert re.search(r"^FORGE_TOKEN=\s*$", content, re.MULTILINE)
    assert not re.search(
        r"\b(ghp_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,}|eyJ[A-Za-z0-9_-]{10,})", content
    )
    assert not re.search(r"\b0x[a-fA-F0-9]{64}\b", content)


def test_rutas_locales_no_dependen_del_cwd_del_tablero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for key in ("DATABASE_URL", "DOCUMENTS_DIR", "BACKUP_DIR"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(REPO_ROOT / "src" / "crypto_manager" / "ui")
    cfg = Settings(_env_file=None)
    assert cfg.sqlite_path() == REPO_ROOT / "data" / "app.db"
    assert cfg.documents_dir == REPO_ROOT / "private_documents"
    assert cfg.backup_dir == REPO_ROOT / "backups"


def test_rpc_max_block_range_configurable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RPC_MAX_BLOCK_RANGE", "50")
    monkeypatch.setenv("POLYGON_RPC_MAX_BLOCK_RANGE", "100")
    monkeypatch.delenv("BASE_RPC_MAX_BLOCK_RANGE", raising=False)
    cfg = Settings(_env_file=None)
    assert cfg.rpc_max_block_range == 50
    assert cfg.max_block_range_for(CHAIN_BASE) == 50
    assert cfg.max_block_range_for(CHAIN_POLYGON) == 100


def test_env_file_absoluto_no_depende_del_cwd_del_tablero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = Path(Settings.model_config["env_file"])
    assert env_file.is_absolute()
    assert env_file == REPO_ROOT / ".env"
    custom_env = tmp_path / ".env"
    custom_env.write_text("CHAIN_SYNC_START_DATE=2026-02-01\n", encoding="utf-8")
    monkeypatch.chdir(REPO_ROOT / "src" / "crypto_manager" / "ui")
    assert Settings(_env_file=custom_env).sync_start_date() == date(2026, 2, 1)


def test_allowed_extensions_normaliza(settings: Settings) -> None:
    assert isinstance(settings.allowed_extensions(), frozenset)
    assert ".pdf" in settings.allowed_extensions()
    assert ".csv" in settings.allowed_extensions()
    custom = Settings(allowed_document_extensions="PDF, .CSV , xlsx")
    assert custom.allowed_extensions() == frozenset({".pdf", ".csv", ".xlsx"})


def test_ensure_directories_crea_rutas_locales(settings: Settings, tmp_path: Path) -> None:
    settings.ensure_directories()
    assert settings.documents_dir.is_dir()
    assert settings.backup_dir.is_dir()
    assert settings.sqlite_path() is not None
    assert settings.sqlite_path().parent.is_dir()
    assert settings.documents_dir.is_relative_to(tmp_path)
    assert settings.backup_dir.is_relative_to(tmp_path)


def test_display_dt_convierte_utc_a_europe_madrid(settings: Settings) -> None:
    summer_utc = datetime(2026, 7, 15, 10, 30, tzinfo=UTC)
    displayed = settings.display_dt(summer_utc)
    assert displayed.tzinfo == ZoneInfo("Europe/Madrid")
    assert displayed.utcoffset() == timedelta(hours=2)
    assert displayed.hour == 12 and displayed.minute == 30
    winter_utc = datetime(2026, 1, 15, 10, 30, tzinfo=UTC)
    assert settings.display_dt(winter_utc).hour == 11
    assert settings.display_dt(datetime(2026, 1, 15, 10, 30)).hour == 11
    assert get_settings().display_timezone == "Europe/Madrid"


def test_constantas_de_red_y_contratos_verificados() -> None:
    from crypto_manager.blockchain.networks import contracts_for_chain, get_network

    assert CHAIN_BASE == 8453
    assert CHAIN_POLYGON == 137
    assert VERIFIED_CONTRACTS == {
        (CHAIN_BASE, "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"): "USDC_BASE",
        (CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"): "USDC_POLYGON",
    }
    assert get_network(CHAIN_BASE).name == "base"
    assert contracts_for_chain(CHAIN_BASE) == {
        "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913": "USDC_BASE"
    }
    with pytest.raises(ValueError, match="Red no soportada"):
        get_network(1)


@pytest.mark.parametrize(
    ("chain_id", "rejected"),
    [
        (CHAIN_BASE, next(iter(EXCLUDED_CONTRACTS[CHAIN_BASE]))),
        (CHAIN_POLYGON, next(iter(EXCLUDED_CONTRACTS[CHAIN_POLYGON]))),
        (CHAIN_BASE, "0x0000000000000000000000000000000000000001"),
        (CHAIN_POLYGON, "0x0000000000000000000000000000000000000001"),
    ],
)
def test_valida_contrato_rechaza_no_registrados(chain_id: int, rejected: str) -> None:
    with pytest.raises(ValueError):
        validate_contract(chain_id, rejected)


def test_valida_contrato_acepta_checksum_sin_distinguir_mayusculas() -> None:
    checksum = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
    assert validate_contract(CHAIN_BASE, checksum.lower()) == ("USDC_BASE", checksum)


def test_redacting_filter_oculta_tokens_y_secretos_en_log() -> None:
    token = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    record = logging.LogRecord(
        "crypto_manager.test",
        logging.INFO,
        __file__,
        1,
        "api_key=%s bearer %s",
        (token, "Bearer abcdefgh12345678"),
        None,
    )
    assert RedactingFilter().filter(record) is True
    formatted = record.getMessage()
    assert token not in formatted
    assert "abcdefgh12345678" not in formatted
    assert "***" in formatted
    assert redact_text("password=supersecret") == "password=***"


def test_despliegues_en_cadenas_distintas_son_activos_diferentes() -> None:
    from crypto_manager.blockchain.networks import validate_contract
    from crypto_manager.config.constants import ASSET_USDC_BASE, ASSET_USDC_POLYGON

    base_asset, _ = validate_contract(CHAIN_BASE, "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913")
    polygon_asset, _ = validate_contract(
        CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
    )
    assert base_asset == ASSET_USDC_BASE
    assert polygon_asset == ASSET_USDC_POLYGON
    assert base_asset != polygon_asset
