"""Creación del motor, sesiones y inicialización del esquema."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from crypto_manager.config import get_settings
from crypto_manager.models import Base

_ENGINES: dict[str, Engine] = {}
SessionLocal: sessionmaker[Session]

# Cabeza de las migraciones de Alembic: la revisión con la que se sella una base nueva.
# Debe coincidir con la última revisión de src/crypto_manager/migrations/versions/.
SCHEMA_REVISION = "d8f3a6c2e917"
VERSION_TABLE = "alembic_version"
CODE_NO_VERSION = "BASE_SIN_VERSION"
CODE_NOT_MIGRATED = "BASE_SIN_MIGRAR"
PREVIOUS_STEP_HINT = (
    "Siga la sección «Migración de una base anterior a las migraciones» de docs/status.md: "
    "copia de seguridad, «alembic stamp d4e7b91c3a20» y después «alembic upgrade head»."
)
UPGRADE_HINT = (
    "Haz una copia de seguridad y aplica las migraciones pendientes con "
    "«uv run alembic upgrade head»."
)


class SchemaError(RuntimeError):
    """La base no tiene el esquema que esta versión espera; no se ha escrito nada."""

    def __init__(self, code: str, message: str) -> None:
        hint = PREVIOUS_STEP_HINT if code == CODE_NO_VERSION else UPGRADE_HINT
        super().__init__(f"{message} {hint}")
        self.code = code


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
    """Prepara la base indicada sin alterar nunca una base con esquema ajeno a esta versión.

    - Base vacía: crea las tablas y la sella con ``SCHEMA_REVISION``.
    - Con tablas y sin ``alembic_version``: lanza ``SchemaError`` con ``BASE_SIN_VERSION``.
    - Con ``alembic_version`` distinta de ``SCHEMA_REVISION``: lanza ``SchemaError`` con
      ``BASE_SIN_MIGRAR``.
    - Con ``alembic_version`` igual a la cabeza: no cambia nada.

    Las migraciones las gestiona Alembic; esta función no importa ``migrations``.
    """
    get_settings().ensure_directories()
    engine = get_engine(database_url)
    tables = set(inspect(engine).get_table_names())

    if VERSION_TABLE not in tables:
        if tables:
            raise SchemaError(
                CODE_NO_VERSION,
                "La base tiene tablas pero no tiene alembic_version: no se modifica.",
            )
        Base.metadata.create_all(engine)
        _stamp_head(engine)
        return engine

    with engine.connect() as conn:
        revisions = conn.execute(text(f"SELECT version_num FROM {VERSION_TABLE}")).scalars().all()
    if list(revisions) != [SCHEMA_REVISION]:
        found = ", ".join(revisions) or "ninguna"
        raise SchemaError(
            CODE_NOT_MIGRATED,
            f"La base está en la revisión {found} y esta versión espera {SCHEMA_REVISION}: "
            "no se modifica.",
        )
    return engine


def _stamp_head(engine: Engine) -> None:
    """Crea la tabla de versión de Alembic y registra la cabeza en una base recién creada."""
    with engine.begin() as conn:
        conn.execute(
            text(
                f"CREATE TABLE {VERSION_TABLE} ("
                "version_num VARCHAR(32) NOT NULL, "
                f"CONSTRAINT {VERSION_TABLE}_pkc PRIMARY KEY (version_num))"
            )
        )
        conn.execute(
            text(f"INSERT INTO {VERSION_TABLE} (version_num) VALUES (:revision)"),
            {"revision": SCHEMA_REVISION},
        )


def init_db() -> Engine:
    """Inicializa el esquema de la base configurada para desarrollo local."""
    return ensure_schema()
