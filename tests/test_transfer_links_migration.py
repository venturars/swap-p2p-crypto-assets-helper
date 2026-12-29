"""Migraciones de enlaces: creación e2b7d4a9c318 y limpieza a4c9e1f7b230 (RF-34 a RF-37).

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
CREACION = "e2b7d4a9c318"
HEAD = "a4c9e1f7b230"
NUEVAS = {"transfer_links", "transfer_link_legs"}
RETIRADAS_ENLACE = {"link_kind", "counterparty_id", "fee_mode", "fee_value", "fee_eur"}
RETIRADAS_MOVIMIENTO = {"amount_linked", "usd_price"}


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


def _columnas(engine: sa.Engine, tabla: str) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns(tabla)}


def test_upgrade_crea_tablas_y_downgrade_las_elimina(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, PREVIA)
        assert NUEVAS.isdisjoint(_tablas(engine))

        command.upgrade(cfg, CREACION)
        assert NUEVAS <= _tablas(engine)
        assert _version(engine) == CREACION

        command.upgrade(cfg, HEAD)
        assert NUEVAS <= _tablas(engine)
        assert _version(engine) == HEAD
        columnas_enlace = _columnas(engine, "transfer_links")
        assert {"notes", "link_date", "is_active", "deactivated_at", "updated_at"} <= (
            columnas_enlace
        )
        assert RETIRADAS_ENLACE.isdisjoint(columnas_enlace)
        columnas_movimiento = _columnas(engine, "transfer_link_legs")
        assert {
            "link_id",
            "side",
            "bank_transaction_id",
            "cash_movement_id",
            "blockchain_transaction_id",
            "asset_code",
            "valuation_status",
            "eur_value",
            "fx_rate_eur_usd",
            "fx_rate_date",
            "fx_source",
            "fx_provider",
            "created_at",
        } <= columnas_movimiento
        assert RETIRADAS_MOVIMIENTO.isdisjoint(columnas_movimiento)

        command.check(cfg)  # alembic check: sin diferencias entre modelos y migraciones

        command.downgrade(cfg, CREACION)
        assert NUEVAS <= _tablas(engine)
        assert {"link_kind", "fee_mode", "fee_value"} <= _columnas(engine, "transfer_links")
        assert "notes" not in _columnas(engine, "transfer_links")

        command.downgrade(cfg, PREVIA)
        assert NUEVAS.isdisjoint(_tablas(engine))
    finally:
        engine.dispose()


def test_limpieza_conserva_filas_con_sus_ids_y_nota_vacia(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, CREACION)
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO cash_movements (id, occurred_at, amount_eur, direction,"
                    " updated_at, created_at) VALUES (1, '2026-01-02T00:00:00.000000Z', '100.00',"
                    " 'incoming', '2026-01-02T00:00:00.000000Z', '2026-01-02T00:00:00.000000Z')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO transfer_links (id, link_kind, counterparty_id, link_date,"
                    " fee_mode, fee_value, fee_eur, is_active, created_at, updated_at)"
                    " VALUES (7, 'own_transfer', NULL, '2026-01-02', 'fixed_eur', '0', NULL, 1,"
                    " '2026-01-02T00:00:00.000000Z', '2026-01-02T00:00:00.000000Z')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO transfer_link_legs (id, link_id, side, cash_movement_id,"
                    " asset_code, amount_linked, valuation_status, eur_value, created_at)"
                    " VALUES (3, 7, 'incoming', 1, 'EUR', '100', 'ok', '100.00',"
                    " '2026-01-02T00:00:00.000000Z')"
                )
            )

        command.upgrade(cfg, HEAD)

        with engine.connect() as conn:
            enlaces = conn.execute(
                sa.text("SELECT id, link_date, notes, is_active FROM transfer_links")
            ).all()
            movimientos = conn.execute(
                sa.text(
                    "SELECT id, link_id, side, cash_movement_id, eur_value FROM transfer_link_legs"
                )
            ).all()
        assert [tuple(f) for f in enlaces] == [(7, "2026-01-02", "", 1)]
        assert [tuple(f) for f in movimientos] == [(3, 7, "incoming", 1, 100)]
    finally:
        engine.dispose()


def test_limpieza_no_toca_contrapartes_ni_auditoria(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    marca = "2026-01-02T00:00:00.000000Z"
    try:
        command.upgrade(cfg, CREACION)
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO counterparties (id, name, kind, created_at)"
                    " VALUES (4, 'Contraparte previa', 'individual', :m)"
                ),
                {"m": marca},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO audit_log (id, entity_type, entity_id, action, actor,"
                    " before_json, after_json, created_at)"
                    " VALUES (9, 'transfer_link', '7', 'create', 'local_user', NULL,"
                    " '{\"notes_changed\": false}', :m)"
                ),
                {"m": marca},
            )
            antes = {
                "counterparties": conn.execute(
                    sa.text("SELECT * FROM counterparties ORDER BY id")
                ).all(),
                "audit_log": conn.execute(sa.text("SELECT * FROM audit_log ORDER BY id")).all(),
            }

        command.upgrade(cfg, HEAD)

        with engine.connect() as conn:
            despues = {
                "counterparties": conn.execute(
                    sa.text("SELECT * FROM counterparties ORDER BY id")
                ).all(),
                "audit_log": conn.execute(sa.text("SELECT * FROM audit_log ORDER BY id")).all(),
            }
        assert [tuple(f) for f in despues["counterparties"]] == [
            tuple(f) for f in antes["counterparties"]
        ]
        assert [tuple(f) for f in despues["audit_log"]] == [tuple(f) for f in antes["audit_log"]]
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
