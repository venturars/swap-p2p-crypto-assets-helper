"""Blindaje de ``ensure_schema`` (RF-22).

Las bases son SQLite temporales de la fixture ``settings``; ninguna prueba toca ``data/app.db``.
Los casos de error comprueban que la base queda igual: mismas tablas, mismo SQL y misma versión.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from crypto_manager.config.settings import Settings
from crypto_manager.database import session as session_module
from crypto_manager.database.session import (
    CODE_NO_VERSION,
    CODE_NOT_MIGRATED,
    SCHEMA_REVISION,
    SchemaError,
    ensure_schema,
)

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "d4e7b91c3a20"
WALLET_A = "0x1111111111111111111111111111111111111111"
CONTRACT_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
CONTRACT_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _snapshot(url: str) -> list[tuple[Any, ...]]:
    """Esquema completo y contenido de ``alembic_version`` si existe."""
    eng = sa.create_engine(url)
    try:
        with eng.connect() as conn:
            schema = conn.execute(
                sa.text("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name")
            ).fetchall()
            tablas = {row[0] for row in schema}
            version: list[tuple[Any, ...]] = []
            if "alembic_version" in tablas:
                version = conn.execute(
                    sa.text("SELECT version_num FROM alembic_version")
                ).fetchall()
            return [tuple(r) for r in schema] + [("version", *r) for r in version]
    finally:
        eng.dispose()


def _tablas(url: str) -> set[str]:
    eng = sa.create_engine(url)
    try:
        return set(sa.inspect(eng).get_table_names())
    finally:
        eng.dispose()


def _versiones(url: str) -> list[str]:
    eng = sa.create_engine(url)
    try:
        with eng.connect() as conn:
            return [r[0] for r in conn.execute(sa.text("SELECT version_num FROM alembic_version"))]
    finally:
        eng.dispose()


def _crear_base_con_tablas_sin_version(url: str) -> None:
    """Base con una tabla ajena y sin ``alembic_version``: el caso de ``data/app.db`` antiguo."""
    eng = sa.create_engine(url)
    try:
        with eng.begin() as conn:
            conn.execute(sa.text("CREATE TABLE legado (id INTEGER PRIMARY KEY, dato TEXT)"))
            conn.execute(sa.text("INSERT INTO legado (dato) VALUES ('original')"))
    finally:
        eng.dispose()


def _sellar_base_con(url: str, revision: str) -> None:
    """Base con tablas de una revisión concreta y ``alembic_version`` con esa revisión."""
    eng = sa.create_engine(url)
    try:
        with eng.begin() as conn:
            conn.execute(sa.text("CREATE TABLE legado (id INTEGER PRIMARY KEY)"))
            conn.execute(
                sa.text(
                    "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
                )
            )
            conn.execute(
                sa.text("INSERT INTO alembic_version (version_num) VALUES (:rev)"),
                {"rev": revision},
            )
    finally:
        eng.dispose()


def test_base_vacia_recibe_esquema_y_se_sella_con_la_cabeza(settings: Settings) -> None:
    url = settings.database_url

    ensure_schema(url)

    assert "wallets" in _tablas(url)
    assert "wallet_networks" in _tablas(url)
    assert _versiones(url) == [SCHEMA_REVISION]


def test_base_con_tablas_sin_version_falla_sin_escribir(settings: Settings) -> None:
    url = settings.database_url
    _crear_base_con_tablas_sin_version(url)
    antes = _snapshot(url)

    with pytest.raises(SchemaError) as error:
        ensure_schema(url)

    assert error.value.code == CODE_NO_VERSION == "BASE_SIN_VERSION"
    assert "docs/status.md" in str(error.value)
    assert "alembic stamp d4e7b91c3a20" in str(error.value)
    assert _snapshot(url) == antes
    assert "alembic_version" not in _tablas(url)
    assert _tablas(url) == {"legado"}


def test_base_en_version_antigua_falla_sin_modificar_nada(settings: Settings) -> None:
    url = settings.database_url
    _sellar_base_con(url, PREVIA)
    antes = _snapshot(url)

    with pytest.raises(SchemaError) as error:
        ensure_schema(url)

    assert error.value.code == CODE_NOT_MIGRATED == "BASE_SIN_MIGRAR"
    assert "uv run alembic upgrade head" in str(error.value)
    assert "alembic stamp" not in str(error.value)
    assert _snapshot(url) == antes
    assert _versiones(url) == [PREVIA]
    assert "wallet_networks" not in _tablas(url)
    assert "wallet_tokens" not in _tablas(url)


def test_base_en_la_cabeza_no_cambia_nada(settings: Settings) -> None:
    url = settings.database_url
    ensure_schema(url)
    antes = _snapshot(url)

    ensure_schema(url)

    assert _snapshot(url) == antes
    assert _versiones(url) == [SCHEMA_REVISION]


def test_error_no_deja_la_base_en_estado_intermedio(settings: Settings) -> None:
    url = settings.database_url
    _crear_base_con_tablas_sin_version(url)

    with pytest.raises(SchemaError):
        ensure_schema(url)

    # Ni la tabla de versión ni tablas nuevas: la base sigue exactamente como la encontró.
    assert _tablas(url) == {"legado"}
    eng = sa.create_engine(url)
    try:
        with eng.connect() as conn:
            filas = conn.execute(sa.text("SELECT dato FROM legado")).scalars().all()
    finally:
        eng.dispose()
    assert list(filas) == ["original"]


def test_constante_coincide_con_la_cabeza_de_alembic() -> None:
    script = ScriptDirectory.from_config(_config())

    assert script.get_current_head() == SCHEMA_REVISION == "a4c9e1f7b230"


def test_paso_previo_sobre_base_temporal_deja_la_base_migrada(settings: Settings) -> None:
    url = settings.database_url
    cfg = _config()
    # Estado de una base anterior a las migraciones: tablas de la revisión previa, sin versión.
    command.upgrade(cfg, PREVIA)
    eng = sa.create_engine(url)
    try:
        with eng.begin() as conn:
            conn.execute(sa.text("DROP TABLE alembic_version"))
    finally:
        eng.dispose()
    with pytest.raises(SchemaError) as sin_version:
        ensure_schema(url)
    assert sin_version.value.code == CODE_NO_VERSION

    # Paso previo de docs/status.md: stamp de la revisión anterior y después upgrade head.
    command.stamp(cfg, PREVIA)
    with pytest.raises(SchemaError) as sin_migrar:
        ensure_schema(url)
    assert sin_migrar.value.code == CODE_NOT_MIGRATED

    command.upgrade(cfg, "head")

    ensure_schema(url)
    columnas = {c["name"] for c in sa.inspect(sa.create_engine(url)).get_columns("wallets")}
    assert "alias" in columnas
    assert _versiones(url) == [SCHEMA_REVISION]


def test_ensure_schema_usa_la_base_pasada(settings: Settings, tmp_path: Path) -> None:
    """La función prepara la base indicada y no la configurada por defecto."""
    otra = tmp_path / "otra" / "base.db"
    url = f"sqlite:///{otra}"

    session_module.ensure_schema(url)

    assert otra.exists()
    assert _versiones(url) == [SCHEMA_REVISION]


def test_migracion_a9d3_siembra_catalogo_y_revision_coincide(settings: Settings) -> None:
    """Escenario 8 y RF-11: la migración del catálogo siembra redes y USDC sin tocar carteras."""
    cfg = _config()
    command.upgrade(cfg, PREVIA)
    eng = sa.create_engine(settings.database_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO wallets (id, address, display_address, chain_id, network, label,"
                    " is_own_wallet, updated_at, created_at) VALUES (1, :a, :a, 8453, 'base',"
                    " 'Mi cartera', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00')"
                ),
                {"a": WALLET_A},
            )
        command.upgrade(cfg, "head")
        with eng.connect() as conn:
            carteras = conn.execute(sa.text("SELECT address FROM wallets")).fetchall()
            redes = conn.execute(
                sa.text(
                    "SELECT chain_id, name, explorer_url, rpc_url, activo"
                    " FROM catalog_networks ORDER BY chain_id"
                )
            ).fetchall()
            tokens = conn.execute(
                sa.text(
                    "SELECT chain_id, contract_address, symbol, decimals, asset_code, activo"
                    " FROM catalog_tokens ORDER BY chain_id"
                )
            ).fetchall()
            version = conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()
    finally:
        eng.dispose()

    assert [tuple(c) for c in carteras] == [(WALLET_A,)]
    assert [tuple(r) for r in redes] == [
        (137, "polygon", "https://polygonscan.com", "https://polygon.drpc.org", 1),
        (8453, "base", "https://basescan.org", "https://mainnet.base.org", 1),
    ]
    assert [tuple(t) for t in tokens] == [
        (137, CONTRACT_POLYGON, "USDC", 6, "USDC_POLYGON", 1),
        (8453, CONTRACT_BASE, "USDC", 6, "USDC_BASE", 1),
    ]
    assert version == SCHEMA_REVISION
