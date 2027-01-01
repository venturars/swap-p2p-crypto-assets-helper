"""Ajustes locales cargados desde variables de entorno y fichero .env."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.config.plan_lifecycle import project_root
from crypto_manager.models.types import as_utc


class Settings(BaseSettings):
    """Configuración del entorno local; no imprime ni registra valores sensibles."""

    model_config = SettingsConfigDict(
        env_file=project_root() / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = "sqlite:///./data/app.db"
    documents_dir: Path = Path("./private_documents")
    backup_dir: Path = Path("./backups")
    rpc_max_block_range: int = 10000
    sync_on_startup: bool = True
    log_level: str = "INFO"
    display_timezone: str = DISPLAY_TZ
    allowed_document_extensions: str = ".pdf,.jpg,.jpeg,.png,.csv,.xlsx,.txt"
    max_document_size_bytes: int = 10485760
    # "frankfurter" consulta fx_api_base_url y cachea en exchange_rates; "manual" solo lee
    # la caché (o una fila introducida a mano) sin llamadas de red.
    fx_rate_source: str = "frankfurter"
    fx_rate_provider: str = "ecb"
    fx_api_base_url: str = "https://api.frankfurter.dev/v2"
    usd_stablecoin_symbols: str = "USDC,USDT,DAI"
    # Precios cripto orientativos vía CoinGecko público (sin clave): URL base y mapeo
    # SÍMBOLO:id separados por comas.
    coingecko_api_base_url: str = "https://api.coingecko.com/api/v3"
    coingecko_ids: str = "ETH:ethereum,WETH:weth,POL:polygon-ecosystem-token"
    default_commission_pct: Decimal = Decimal("0.025")
    # "allow_loss" computa la pérdida en la venta y la recompra abre lote nuevo;
    # "defer_loss" difiere la pérdida si hay recompra del mismo activo.
    tax_repurchase_rule: str = "allow_loss"
    jupyter_port: int = 8888
    jupyter_token: str = ""

    # Open Banking AIS de solo lectura (Enable Banking, modalidad cuentas vinculadas propias).
    # Se aceptan las dos grafías de las variables: ENABLEBANKING_* (documentada) y
    # ENABLE_BANKING_* (nombre del campo), porque pydantic-settings no elimina guiones.
    enable_banking_app_id: str = Field(
        "", validation_alias=AliasChoices("ENABLEBANKING_APP_ID", "ENABLE_BANKING_APP_ID")
    )
    enable_banking_private_key_path: Path | None = Field(
        None,
        validation_alias=AliasChoices(
            "ENABLEBANKING_PRIVATE_KEY_PATH", "ENABLE_BANKING_PRIVATE_KEY_PATH"
        ),
    )
    enable_banking_api_base_url: str = Field(
        "https://api.enablebanking.com",
        validation_alias=AliasChoices("ENABLEBANKING_API_BASE_URL", "ENABLE_BANKING_API_BASE_URL"),
    )
    enable_banking_aspsp_name: str = Field(
        "Revolut",
        validation_alias=AliasChoices("ENABLEBANKING_ASPSP_NAME", "ENABLE_BANKING_ASPSP_NAME"),
    )
    enable_banking_aspsp_country: str = Field(
        "ES",
        validation_alias=AliasChoices(
            "ENABLEBANKING_ASPSP_COUNTRY", "ENABLE_BANKING_ASPSP_COUNTRY"
        ),
    )
    enable_banking_redirect_url: str = Field(
        "https://127.0.0.1:8889/",
        validation_alias=AliasChoices("ENABLEBANKING_REDIRECT_URL", "ENABLE_BANKING_REDIRECT_URL"),
    )
    # Espera del retorno local de la autorización AIS (30 a 900 segundos).
    enable_banking_callback_timeout_seconds: int = Field(
        300,
        ge=30,
        le=900,
        validation_alias=AliasChoices(
            "ENABLEBANKING_CALLBACK_TIMEOUT_SECONDS", "ENABLE_BANKING_CALLBACK_TIMEOUT_SECONDS"
        ),
    )

    @field_validator("database_url", mode="after")
    @classmethod
    def _anchor_sqlite_url(cls, value: str) -> str:
        """Ancla las rutas SQLite relativas a la raíz, no al cwd del cuaderno."""
        if not value.startswith("sqlite:///") or value.startswith("sqlite:////"):
            return value
        raw = value.removeprefix("sqlite:///")
        path, sep, suffix = raw.partition("?")
        if path == ":memory:" or path.startswith("/"):
            return value
        return f"sqlite:///{project_root() / path}{sep}{suffix}"

    @field_validator("documents_dir", "backup_dir", mode="after")
    @classmethod
    def _anchor_local_dir(cls, value: Path) -> Path:
        """Ancla los directorios relativos a la raíz del proyecto."""
        return value if value.is_absolute() else project_root() / value

    def allowed_extensions(self) -> frozenset[str]:
        """Extensiones permitidas normalizadas en minúsculas con punto inicial."""
        extensions = frozenset(
            "." + part.strip().lower().lstrip(".")
            for part in self.allowed_document_extensions.split(",")
            if part.strip()
        )
        return extensions

    def ensure_directories(self) -> None:
        """Crea los directorios locales necesarios con permisos restrictivos."""
        directories = [self.documents_dir, self.backup_dir]
        if self.database_url.startswith("sqlite"):
            db_path = self.sqlite_path()
            if db_path is not None and str(db_path) != ":memory:":
                directories.append(db_path.parent)
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
            try:
                directory.chmod(0o700)
            except OSError:
                # En sistemas sin chmod POSIX se mantiene el permiso del sistema.
                pass
        if self.database_url.startswith("sqlite"):
            db_path = self.sqlite_path()
            if db_path is not None and db_path.is_file():
                try:
                    db_path.chmod(0o600)
                except OSError:
                    pass

    def sqlite_path(self) -> Path | None:
        """Devuelve la ruta del fichero SQLite o None si el backend no es SQLite."""
        if not self.database_url.startswith("sqlite"):
            return None
        raw = self.database_url.split("://", 1)[1].split("?", 1)[0].split("#", 1)[0]
        # sqlite:////ruta/absoluta -> /ruta/absoluta; sqlite:///./ruta -> ./ruta
        if raw.startswith("//"):
            return Path(raw[1:])
        if raw == "/:memory:":
            return Path(":memory:")
        return Path(raw.lstrip("/"))

    def display_dt(self, dt: datetime) -> datetime:
        """Convierte un instante a la zona horaria de visualización configurada."""
        return as_utc(dt).astimezone(ZoneInfo(self.display_timezone))

    def to_display(self, dt: datetime) -> datetime:
        """Alias explícito de display_dt para USER-facing timestamps."""
        return self.display_dt(dt)

    def stablecoin_symbols(self) -> frozenset[str]:
        """Símbolos configurados con paridad 1:1 frente al USD."""
        return frozenset(
            symbol.strip().upper()
            for symbol in self.usd_stablecoin_symbols.split(",")
            if symbol.strip()
        )

    def coingecko_id_map(self) -> dict[str, str]:
        """Mapeo de símbolos a identificadores de CoinGecko desde pares SÍMBOLO:id."""
        mapping: dict[str, str] = {}
        for pair in self.coingecko_ids.split(","):
            symbol, sep, asset_id = pair.partition(":")
            if not sep:
                continue
            symbol, asset_id = symbol.strip().upper(), asset_id.strip()
            if symbol and asset_id:
                mapping[symbol] = asset_id
        return mapping


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la configuración cacheada."""
    return Settings()


def reload_settings() -> Settings:
    """Descarta la caché y vuelve a leer la configuración (útil en tests)."""
    get_settings.cache_clear()
    return get_settings()
