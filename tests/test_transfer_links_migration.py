"""Migración e2b7d4a9c318: crea ``transfer_links`` y ``transfer_link_legs`` (RF-12, escenario 13).

Las bases son SQLite temporales de la fixture ``settings``; ninguna prueba toca ``data/app.db``.
"""

from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from crypto_manager.config.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "c5a2e8d1f473"
HEAD = "e2b7d4a9c318"
NUEVAS = {"transfer_links", "transfer_link_legs"}


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _tablas(engine: sa.Engine) -> set[str]:
    return set(sa.inspect(engine).get_table_names())


def _version(engine: sa.Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


def test_upgrade_crea_tablas_y_downgrade_las_elimina(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, PREVIA)
        assert NUEVAS.isdisjoint(_tablas(engine))

        command.upgrade(cfg, HEAD)
        assert NUEVAS <= _tablas(engine)
        assert _version(engine) == HEAD
        columnas_enlace = {c["name"] for c in sa.inspect(engine).get_columns("transfer_links")}
        assert {
            "link_kind",
            "counterparty_id",
            "link_date",
            "fee_mode",
            "fee_value",
            "fee_eur",
            "is_active",
            "deactivated_at",
            "updated_at",
        } <= columnas_enlace
        columnas_pata = {c["name"] for c in sa.inspect(engine).get_columns("transfer_link_legs")}
        assert {
            "link_id",
            "side",
            "bank_transaction_id",
            "cash_movement_id",
            "blockchain_transaction_id",
            "amount_linked",
            "valuation_status",
            "eur_value",
            "usd_price",
            "fx_rate_eur_usd",
            "fx_rate_date",
            "fx_source",
            "fx_provider",
        } <= columnas_pata

        command.check(cfg)  # alembic check: sin diferencias entre modelos y migraciones

        command.downgrade(cfg, PREVIA)
        assert NUEVAS.isdisjoint(_tablas(engine))
    finally:
        engine.dispose()


def test_upgrade_head_sobre_base_vacia_deja_la_cabeza(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, "head")
        assert _version(engine) == HEAD
        assert NUEVAS <= _tablas(engine)
    finally:
        engine.dispose()
