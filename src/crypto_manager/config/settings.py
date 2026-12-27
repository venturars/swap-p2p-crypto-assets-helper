"""Ajustes locales cargados desde variables de entorno y fichero .env."""

from __future__ import annotations

import os
import re
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from pydantic import field_validator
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
    base_rpc_url: str = "https://mainnet.base.org"
    polygon_rpc_url: str = "https://polygon.drpc.org"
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
    default_commission_pct: Decimal = Decimal("0.025")
    # "allow_loss" computa la pérdida en la venta y la recompra abre lote nuevo;
    # "defer_loss" difiere la pérdida si hay recompra del mismo activo.
    tax_repurchase_rule: str = "allow_loss"
    jupyter_port: int = 8888
    jupyter_token: str = ""

    # Open Banking AIS de solo lectura (Enable Banking, modalidad cuentas vinculadas propias).
    enable_banking_app_id: str = ""
    enable_banking_private_key_path: Path | None = None
    enable_banking_api_base_url: str = "https://api.enablebanking.com"
    enable_banking_aspsp_name: str = "Revolut"
    enable_banking_aspsp_country: str = "ES"
    enable_banking_redirect_url: str = "http://127.0.0.1:8888/"

    # Fecha de inicio de la sincronización on-chain (AAAA-MM-DD, 00:00 UTC). Texto tal cual:
    # se valida con sync_start_date() al sincronizar, para que el arranque no dependa de ella.
    chain_sync_start_date: str | None = None

    @field_validator("chain_sync_start_date", mode="before")
    @classmethod
    def _start_date_as_text(cls, value: Any) -> Any:
        """Acepta un date de Python, guarda texto AAAA-MM-DD y trata la cadena vacía como ausente."""
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and not value.strip():
            return None
        return value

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

    def sync_start_date(self) -> date:
        """Devuelve la fecha de inicio validada. Lanza ValueError si falta o no es válida."""
        raw = self.chain_sync_start_date
        if isinstance(raw, date):
            return raw
        text = (raw or "").strip()
        if not text:
            raise ValueError(
                "CHAIN_SYNC_START_DATE no está definida; la sincronización no se ejecuta"
            )
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            raise ValueError("CHAIN_SYNC_START_DATE debe tener el formato AAAA-MM-DD")
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("CHAIN_SYNC_START_DATE no es una fecha válida") from exc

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


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la configuración cacheada."""
    return Settings()


def reload_settings() -> Settings:
    """Descarta la caché y vuelve a leer la configuración (útil en tests)."""
    get_settings.cache_clear()
    return get_settings()


def rpc_url_for(env_var: str, settings: Settings | None = None) -> str | None:
    """Devuelve la URL de RPC indicada por el nombre de variable, o None si no está definida.

    Si el nombre coincide con un campo de ``Settings`` (``BASE_RPC_URL``, ``POLYGON_RPC_URL``)
    usa ese campo; si no, lee el entorno del proceso y después ``.env``. La URL no se registra.
    """
    name = env_var.strip()
    field = name.lower()
    if field in Settings.model_fields:
        value = getattr(settings or get_settings(), field, None)
        text = str(value).strip() if value is not None else ""
        return text or None
    raw = os.environ.get(name)
    if raw is None:
        raw = dotenv_values(project_root() / ".env").get(name)
    text = (raw or "").strip()
    return text or None
