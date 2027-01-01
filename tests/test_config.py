"""Configuración local, constantes de red y redacción de secretos en logs."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.orm import Session

from crypto_manager.blockchain.networks import EXCLUDED_CONTRACTS, validate_contract
from crypto_manager.config import constants
from crypto_manager.config.constants import CHAIN_BASE, CHAIN_POLYGON
from crypto_manager.config.logging import RedactingFilter, redact_text
from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.models import CatalogToken
from crypto_manager.repositories import catalog

USDC_BASE_ADDRESS = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_ENV_VARS = (
    "APP_ENV",
    "DATABASE_URL",
    "DOCUMENTS_DIR",
    "BACKUP_DIR",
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
    cfg = Settings(_env_file=None)
    assert cfg.rpc_max_block_range == 50


def test_env_file_absoluto_no_depende_del_cwd_del_tablero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = Path(Settings.model_config["env_file"])
    assert env_file.is_absolute()
    assert env_file == REPO_ROOT / ".env"
    custom_env = tmp_path / ".env"
    custom_env.write_text("DEFAULT_COMMISSION_PCT=0.03\n", encoding="utf-8")
    monkeypatch.chdir(REPO_ROOT / "src" / "crypto_manager" / "ui")
    assert Settings(_env_file=custom_env).default_commission_pct == Decimal("0.03")


def test_variables_enablebanking_aceptan_ambas_grafias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from crypto_manager.banking.enable_banking import EnableBankingProvider

    for key in (
        "ENABLEBANKING_APP_ID",
        "ENABLEBANKING_PRIVATE_KEY_PATH",
        "ENABLEBANKING_REDIRECT_URL",
        "ENABLE_BANKING_APP_ID",
        "ENABLE_BANKING_PRIVATE_KEY_PATH",
        "ENABLE_BANKING_REDIRECT_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    key_file = tmp_path / "private.key"
    key_file.write_text("clave-local", encoding="utf-8")
    custom_env = tmp_path / ".env"
    custom_env.write_text(
        f"ENABLEBANKING_APP_ID=app-uuid\n"
        f"ENABLEBANKING_PRIVATE_KEY_PATH={key_file}\n"
        f"ENABLEBANKING_REDIRECT_URL=https://127.0.0.1:8888/\n",
        encoding="utf-8",
    )
    cfg = Settings(_env_file=custom_env)
    assert cfg.enable_banking_app_id == "app-uuid"
    assert cfg.enable_banking_private_key_path == key_file
    assert cfg.enable_banking_redirect_url == "https://127.0.0.1:8888/"
    assert EnableBankingProvider(cfg).configured is True

    monkeypatch.setenv("ENABLE_BANKING_APP_ID", "otro-uuid")
    assert Settings(_env_file=custom_env).enable_banking_app_id == "otro-uuid"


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


def test_constantes_de_red_y_catalogo_sembrado(session: Session) -> None:
    """El catálogo sembrado sustituye a NETWORKS y VERIFIED_CONTRACTS como fuente."""
    assert CHAIN_BASE == 8453
    assert CHAIN_POLYGON == 137
    assert not hasattr(constants, "VERIFIED_CONTRACTS")
    assert catalog.get_network(session, CHAIN_BASE).name == "base"
    assert catalog.get_network(session, 1) is None
    tokens = catalog.list_tokens(session, chain_id=CHAIN_BASE)
    assert [(t.contract_address, t.asset_code) for t in tokens] == [
        (USDC_BASE_ADDRESS, "USDC_BASE")
    ]


def _fila_usdc_base(activo: bool = True) -> CatalogToken:
    """Fila del catálogo tal como la deja la migración; no se añade a ninguna sesión."""
    return CatalogToken(
        chain_id=CHAIN_BASE,
        contract_address=USDC_BASE_ADDRESS,
        symbol="USDC",
        decimals=6,
        asset_code="USDC_BASE",
        activo=activo,
    )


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
        validate_contract(None, chain_id, rejected)


def test_valida_contrato_rechaza_fila_dada_de_baja() -> None:
    with pytest.raises(ValueError, match="no está registrado"):
        validate_contract(_fila_usdc_base(activo=False), CHAIN_BASE, USDC_BASE_ADDRESS)


def test_valida_contrato_acepta_checksum_sin_distinguir_mayusculas() -> None:
    assert validate_contract(_fila_usdc_base(), CHAIN_BASE, USDC_BASE_ADDRESS.lower()) == (
        "USDC_BASE",
        USDC_BASE_ADDRESS,
    )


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


def test_despliegues_en_cadenas_distintas_son_activos_diferentes(session: Session) -> None:
    from crypto_manager.config.constants import ASSET_USDC_BASE, ASSET_USDC_POLYGON

    base = catalog.get_token(session, CHAIN_BASE, USDC_BASE_ADDRESS)
    polygon = catalog.get_token(
        session, CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
    )
    base_asset, _ = validate_contract(base, CHAIN_BASE, USDC_BASE_ADDRESS)
    polygon_asset, _ = validate_contract(
        polygon, CHAIN_POLYGON, "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
    )
    assert base_asset == ASSET_USDC_BASE
    assert polygon_asset == ASSET_USDC_POLYGON
    assert base_asset != polygon_asset


def test_coingecko_ids_parseo_y_defecto(monkeypatch: pytest.MonkeyPatch) -> None:
    """RF-04: el mapeo de símbolos a ids de CoinGecko y la URL base son configurables."""
    monkeypatch.delenv("COINGECKO_IDS", raising=False)
    monkeypatch.delenv("COINGECKO_API_BASE_URL", raising=False)
    cfg = Settings(_env_file=None)
    assert cfg.coingecko_api_base_url == "https://api.coingecko.com/api/v3"
    assert cfg.coingecko_ids == "ETH:ethereum,WETH:weth,POL:polygon-ecosystem-token"
    assert cfg.coingecko_id_map() == {
        "ETH": "ethereum",
        "WETH": "weth",
        "POL": "polygon-ecosystem-token",
    }

    monkeypatch.setenv(
        "COINGECKO_IDS", " eth : ethereum , POL : polygon-ecosystem-token , MALO, :x, Y: "
    )
    monkeypatch.setenv("COINGECKO_API_BASE_URL", "https://precios.example/v9")
    custom = Settings(_env_file=None)
    assert custom.coingecko_id_map() == {
        "ETH": "ethereum",
        "POL": "polygon-ecosystem-token",
    }
    assert custom.coingecko_api_base_url == "https://precios.example/v9"

    example = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    declared = {
        line.split("=", 1)[0].strip()
        for line in example.splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
    }
    assert {"COINGECKO_IDS", "COINGECKO_API_BASE_URL"} <= declared
