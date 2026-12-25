"""Configuración local, constantes de red y redacción de secretos en logs."""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from crypto_manager.blockchain.networks import BRIDGED_USDC_CONTRACTS, validate_native_usdc
from crypto_manager.config.constants import (
    CHAIN_BASE,
    CHAIN_POLYGON,
    NATIVE_USDC_CONTRACTS,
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
    assert not re.search(r"\b(ghp_[A-Za-z0-9]{16,}|sk-[A-Za-z0-9]{16,}|eyJ[A-Za-z0-9_-]{10,})", content)
    assert not re.search(r"\b0x[a-fA-F0-9]{64}\b", content)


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
    summer_utc = datetime(2026, 7, 15, 10, 30, tzinfo=timezone.utc)
    displayed = settings.display_dt(summer_utc)
    assert displayed.tzinfo == ZoneInfo("Europe/Madrid")
    assert displayed.utcoffset() == timedelta(hours=2)
    assert displayed.hour == 12 and displayed.minute == 30
    winter_utc = datetime(2026, 1, 15, 10, 30, tzinfo=timezone.utc)
    assert settings.display_dt(winter_utc).hour == 11
    assert settings.display_dt(datetime(2026, 1, 15, 10, 30)).hour == 11
    assert get_settings().display_timezone == "Europe/Madrid"


def test_constantas_de_red_y_usdc_nativo_exacto() -> None:
    from crypto_manager.blockchain.networks import native_usdc_for

    assert CHAIN_BASE == 8453
    assert CHAIN_POLYGON == 137
    assert NATIVE_USDC_CONTRACTS == {
        8453: "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        137: "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",
    }
    assert native_usdc_for(CHAIN_BASE) == NATIVE_USDC_CONTRACTS[CHAIN_BASE]
    assert native_usdc_for(CHAIN_POLYGON) == NATIVE_USDC_CONTRACTS[CHAIN_POLYGON]
    with pytest.raises(ValueError, match="Red no soportada"):
        native_usdc_for(1)


@pytest.mark.parametrize(
    ("chain_id", "rejected"),
    [
        (CHAIN_BASE, next(iter(BRIDGED_USDC_CONTRACTS[CHAIN_BASE]))),
        (CHAIN_POLYGON, next(iter(BRIDGED_USDC_CONTRACTS[CHAIN_POLYGON]))),
        (CHAIN_BASE, "0x0000000000000000000000000000000000000001"),
        (CHAIN_POLYGON, "0x0000000000000000000000000000000000000001"),
    ],
)
def test_valida_usdc_nativo_rechaza_bridged_y_desconocidos(
    chain_id: int, rejected: str
) -> None:
    with pytest.raises(ValueError):
        validate_native_usdc(chain_id, rejected)


def test_valida_usdc_nativo_acepta_checksum_sin_distinguir_mayusculas() -> None:
    expected = NATIVE_USDC_CONTRACTS[CHAIN_BASE]
    assert validate_native_usdc(CHAIN_BASE, expected.lower()) == expected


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
