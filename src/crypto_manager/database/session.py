"""Creación del motor, sesiones y inicialización del esquema."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from crypto_manager.config import get_settings
from crypto_manager.models import Base

_ENGINES: dict[str, Engine] = {}
SessionLocal: sessionmaker[Session]


def _sqlite_file_path(database_url: str) -> Path | None:
    if not database_url.startswith("sqlite"):
        return None
    raw = database_url.split("://", 1)[1].split("?", 1)[0].split("#", 1)[0]
    if raw.startswith("//"):
        return Path(raw[1:])
    if raw == "/:memory:":
        return Path(":memory:")
    return Path(raw.lstrip("/"))


def _attach_sqlite_pragmas(dbapi_connection: object, _record: object) -> None:
    cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def _new_engine(database_url: str) -> Engine:
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    db_file = _sqlite_file_path(database_url)
    if db_file is not None:
        db_file.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(database_url, connect_args=connect_args, future=True)
    if database_url.startswith("sqlite"):
        event.listen(engine, "connect", _attach_sqlite_pragmas)
    return engine


def get_engine(database_url: str | None = None) -> Engine:
    """Devuelve un engine cacheado por URL."""
    url = database_url or get_settings().database_url
    if url not in _ENGINES:
        _ENGINES[url] = _new_engine(url)
    return _ENGINES[url]


def reset_engine() -> None:
    """Cierra y descarta los engines cacheados (útil en tests)."""
    global SessionLocal
    for engine in _ENGINES.values():
        engine.dispose()
    _ENGINES.clear()
    SessionLocal = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)


engine: Engine = get_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transacción con commit al salir sin error y rollback en caso contrario."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def ensure_schema(database_url: str | None = None) -> Engine:
    """Crea directorios y tablas para la URL indicada; Alembic gestiona migraciones."""
    get_settings().ensure_directories()
    engine = get_engine(database_url)
    Base.metadata.create_all(engine)
    return engine


def init_db() -> Engine:
    """Inicializa el esquema de la base configurada para desarrollo local."""
    return ensure_schema()
