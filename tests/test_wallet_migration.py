"""Migración ``f3a8c1d5e902``: carteras por dirección, redes, tokens y destinos de sincronización.

Cada prueba aplica Alembic sobre una base SQLite temporal (la del fixture ``settings``): nunca
toca ``data/app.db``. El estado previo se crea con SQL del esquema de la fase 2, que es la
revisión ``d4e7b91c3a20``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext

from crypto_manager.config.settings import Settings
from crypto_manager.models import Base

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "d4e7b91c3a20"
BASE = 8453
POLYGON = 137
ADDRESS = "0xabcdef0123456789abcdef0123456789abcdef01"
OTRA = "0x2222222222222222222222222222222222222222"
TS = "2026-01-01T00:00:00+00:00"
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
USDC_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _engine(settings: Settings) -> sa.Engine:
    return sa.create_engine(settings.database_url)


def _execute(engine: sa.Engine, sql: str, params: dict[str, Any] | None = None) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(sql), params or {})


def _rows(engine: sa.Engine, sql: str) -> list[tuple[Any, ...]]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql)).fetchall()]


def _sembrar_fase_dos(engine: sa.Engine) -> None:
    """Dos filas de ``wallets`` con la misma dirección, una por red, con transacciones y
    sincronizaciones; y un token USDC de la red base con su activo."""
    _execute(
        engine,
        """
        INSERT INTO wallets (id, address, display_address, chain_id, network, label,
                             is_own_wallet, updated_at, created_at)
        VALUES (1, :a, '0xAbCdEf', 8453, 'base', 'Mi cartera', 1, :t, :t),
               (2, :a, '0xAbCdEf', 137, 'polygon', NULL, 1, :t, :t),
               (3, :otra, '0x2222', 8453, 'base', 'Ajena', 0, :t, :t)
        """,
        {"a": ADDRESS, "otra": OTRA, "t": TS},
    )
    _execute(
        engine,
        "INSERT INTO assets (id, code, name, asset_type, decimals, created_at) "
        "VALUES (1, 'USDC_BASE', 'USDC Base', 'crypto', 6, :t)",
        {"t": TS},
    )
    _execute(
        engine,
        """
        INSERT INTO tokens (id, chain_id, contract_address, original_address, symbol, decimals,
                            asset_id, is_native_issuance, created_at)
        VALUES (1, 8453, :c, :c, 'USDC', 6, 1, 1, :t)
        """,
        {"c": USDC_BASE, "t": TS},
    )
    _execute(
        engine,
        """
        INSERT INTO blockchain_transactions (id, chain_id, tx_hash, log_index, block_number,
            block_timestamp, token_id, asset_id, wallet_id, direction, amount,
            confirmation_status, confirmations, updated_at, created_at)
        VALUES (1, 8453, '0x01', 0, 10, :t, 1, 1, 2, 'incoming', '1', 'confirmed', 3, :t, :t),
               (2, 137, '0x02', 0, 11, :t, 1, 1, 1, 'outgoing', '2', 'confirmed', 3, :t, :t),
               (3, 8453, '0x03', 0, 12, :t, 1, 1, 3, 'incoming', '4', 'confirmed', 3, :t, :t)
        """,
        {"t": TS},
    )
    _execute(
        engine,
        """
        INSERT INTO sync_history (id, source_type, target, start_block, status, records_inserted,
            records_skipped, started_at, created_at)
        VALUES (1, 'blockchain', 'wallet:1', 0, 'completed', 0, 0, :t, :t),
               (2, 'blockchain', 'wallet:2', 0, 'completed', 0, 0, :t, :t),
               (3, 'blockchain', 'wallet:3', 0, 'completed', 0, 0, :t, :t),
               (4, 'blockchain', 'base', 0, 'completed', 0, 0, :t, :t)
        """,
        {"t": TS},
    )


def _migrar_fase_dos(settings: Settings) -> sa.Engine:
    cfg = _config()
    command.upgrade(cfg, PREVIA)
    engine = _engine(settings)
    _sembrar_fase_dos(engine)
    command.upgrade(cfg, "head")
    return engine


def test_migracion_sobre_base_vacia_deja_el_modelo_nuevo(settings: Settings) -> None:
    """RNF-05: una base vacía migra al esquema unificado, sin columnas de la fase 2."""
    command.upgrade(_config(), "head")
    engine = _engine(settings)

    columnas = {c["name"] for c in sa.inspect(engine).get_columns("wallets")}
    assert {"alias", "is_active", "deactivated_at", "blocked_until"} <= columnas
    assert not {"chain_id", "network", "label", "is_own_wallet"} & columnas
    assert {"wallet_networks", "wallet_tokens"} <= set(sa.inspect(engine).get_table_names())


def test_esquema_migrado_coincide_con_los_modelos(settings: Settings) -> None:
    """RNF-04: ``alembic check`` no encuentra diferencias entre modelos y migraciones."""
    command.upgrade(_config(), "head")
    engine = _engine(settings)

    with engine.connect() as conn:
        contexto = MigrationContext.configure(conn)
        diferencias = compare_metadata(contexto, Base.metadata)

    assert diferencias == []


def test_migracion_fusiona_filas_por_direccion(settings: Settings) -> None:
    """Escenario 8: queda una cartera con esa dirección y sus dos redes; las transacciones de
    la fila fusionada apuntan a la cartera superviviente."""
    engine = _migrar_fase_dos(settings)

    carteras = _rows(engine, "SELECT id, address, alias, is_active FROM wallets ORDER BY id")
    assert carteras == [(1, ADDRESS, "Mi cartera", 1), (3, OTRA, "Ajena", 0)]
    redes = _rows(engine, "SELECT wallet_id, chain_id FROM wallet_networks ORDER BY chain_id")
    assert redes == [(1, POLYGON), (1, BASE), (3, BASE)]
    txs = _rows(engine, "SELECT id, wallet_id FROM blockchain_transactions ORDER BY id")
    assert txs == [(1, 1), (2, 1), (3, 3)]


def test_migracion_reescribe_destinos_de_sync(settings: Settings) -> None:
    """Escenario 8 y RF-15: ``wallet:<id>`` pasa a ``wallet:<cartera>:<red>``; los destinos de
    red no cambian."""
    engine = _migrar_fase_dos(settings)

    destinos = _rows(engine, "SELECT id, target FROM sync_history ORDER BY id")
    assert destinos == [
        (1, "wallet:1:8453"),
        (2, "wallet:1:137"),
        (3, "wallet:3:8453"),
        (4, "base"),
    ]


def test_migracion_asigna_el_usdc_verificado_de_cada_red(settings: Settings) -> None:
    """Escenario 8 y RF-15: cada red de la cartera sigue el USDC verificado de esa red."""
    engine = _migrar_fase_dos(settings)

    seguidos = _rows(
        engine,
        """
        SELECT wt.wallet_id, t.chain_id, t.contract_address
        FROM wallet_tokens wt JOIN tokens t ON t.id = wt.token_id
        ORDER BY wt.wallet_id, t.chain_id
        """,
    )
    assert (1, BASE, USDC_BASE) in seguidos
    assert (1, POLYGON, USDC_POLYGON) in seguidos
    assert len([s for s in seguidos if s[0] == 1]) == 2


def test_migracion_no_pierde_transacciones_ni_sincronizaciones(settings: Settings) -> None:
    """RNF-05: los recuentos de transacciones y de sincronizaciones no cambian."""
    engine = _migrar_fase_dos(settings)

    assert _rows(engine, "SELECT COUNT(*) FROM blockchain_transactions") == [(3,)]
    assert _rows(engine, "SELECT COUNT(*) FROM sync_history") == [(4,)]


def test_migracion_marca_inactiva_la_cartera_que_no_era_propia(settings: Settings) -> None:
    """RF-15: ``is_own_wallet = 0`` pasa a cartera inactiva."""
    engine = _migrar_fase_dos(settings)

    activa = _rows(engine, "SELECT is_active FROM wallets WHERE id = 3")
    assert activa == [(0,)]


def test_migracion_no_deja_redes_duplicadas(settings: Settings) -> None:
    """RF-04: la pareja (cartera, red) es única tras fusionar las filas de una misma dirección."""
    engine = _migrar_fase_dos(settings)

    with pytest.raises(sa.exc.IntegrityError):
        _execute(
            engine,
            "INSERT INTO wallet_networks (wallet_id, chain_id, created_at) VALUES (1, 8453, :t)",
            {"t": TS},
        )


def test_migracion_no_tiene_downgrade(settings: Settings) -> None:
    """La migración no revierte: indica restaurar la copia de seguridad."""
    command.upgrade(_config(), "head")

    with pytest.raises(NotImplementedError, match="copia de seguridad"):
        command.downgrade(_config(), PREVIA)


def test_usdc_de_la_migracion_coincide_con_la_siembra_del_catalogo() -> None:
    """La copia literal del USDC de f3a8c1d5e902 coincide con la siembra de a9d3e6f1c825."""
    carpeta = ROOT / "src/crypto_manager/migrations/versions"

    def _cargar(prefijo: str) -> Any:
        ruta = next(carpeta.glob(f"{prefijo}_*.py"))
        spec = importlib.util.spec_from_file_location(prefijo, ruta)
        assert spec is not None and spec.loader is not None
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
        return modulo

    unificada = _cargar("f3a8c1d5e902")
    catalogo = _cargar("a9d3e6f1c825")
    sembrados = {fila["chain_id"]: fila for fila in catalogo.SEED_TOKENS}

    for chain_id, datos in unificada.VERIFIED_USDC.items():
        assert sembrados[chain_id]["contract_address"] == datos["checksum"]
        assert sembrados[chain_id]["asset_code"] == datos["asset_code"]
