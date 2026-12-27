"""Fixtures comunes: SQLite efímero, directorios temporales y servicios aislados."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from catalog_seed import seed_catalog
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from crypto_manager.backup.service import BackupService
from crypto_manager.config import get_settings
from crypto_manager.config.settings import Settings
from crypto_manager.database import session as session_module
from crypto_manager.database.session import reset_engine
from crypto_manager.documents.service import DocumentService
from crypto_manager.models import Base
from crypto_manager.operations.service import AccountingService, CashService, OperationService


def _attach_sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


@pytest.fixture
def settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Settings]:
    """Ajustes con rutas de tmp_path; restaura la configuración y los engines al terminar."""
    db_path = tmp_path / "data" / "app.db"
    env_values = {
        "APP_ENV": "test",
        "DATABASE_URL": f"sqlite:///{db_path}",
        "DOCUMENTS_DIR": str(tmp_path / "private_documents"),
        "BACKUP_DIR": str(tmp_path / "backups"),
        "BASE_RPC_URL": "https://mainnet.base.org",
        "POLYGON_RPC_URL": "https://polygon.drpc.org",
        "SYNC_ON_STARTUP": "false",
        "LOG_LEVEL": "INFO",
        "DISPLAY_TIMEZONE": "Europe/Madrid",
    }
    for key, value in env_values.items():
        monkeypatch.setenv(key, value)
    get_settings.cache_clear()
    cfg = Settings()
    cfg.ensure_directories()
    yield cfg
    get_settings.cache_clear()
    for cached in list(session_module._ENGINES.values()):
        cached.dispose()
    session_module._ENGINES.clear()
    reset_engine()
    for cached in list(session_module._ENGINES.values()):
        cached.dispose()
    session_module._ENGINES.clear()


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    """Engine SQLite temporal con las tablas creadas, sellado con la cabeza y PRAGMA activo."""
    eng = create_engine(
        settings.database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )
    event.listen(eng, "connect", _attach_sqlite_pragmas)
    Base.metadata.create_all(eng)
    # Sella la base como lo haría ensure_schema con una base vacía: la UI exige versión.
    session_module._stamp_head(eng)
    with sessionmaker(bind=eng, expire_on_commit=False)() as seed:
        seed_catalog(seed)
        seed.commit()
    session_module._ENGINES[settings.database_url] = eng
    session_module.SessionLocal = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)
    try:
        yield eng
    finally:
        eng.dispose()
        session_module._ENGINES.pop(settings.database_url, None)


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Sesión de trabajo aislada con rollback y cierre garantizados."""
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    db = maker()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture
def services(settings: Settings, session: Session) -> SimpleNamespace:
    """Servicios de dominio compartiendo la sesión temporal."""
    return SimpleNamespace(
        operations=OperationService(session),
        cash=CashService(session),
        accounting=AccountingService(session),
        documents=DocumentService(settings, session),
        backup=BackupService(settings, session),
    )
