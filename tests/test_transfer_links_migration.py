"""Migraciones de enlaces: creación e2b7d4a9c318, limpieza a4c9e1f7b230 (RF-34 a RF-37) y
enlaces siempre valorados d8f3a6c2e917 (RF-45 y RF-47).

Las bases son SQLite temporales de la fixture ``settings``; ninguna prueba toca ``data/app.db``.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from crypto_manager.config.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "c5a2e8d1f473"
CREACION = "e2b7d4a9c318"
LIMPIEZA = "a4c9e1f7b230"
HEAD = "d8f3a6c2e917"
VALORACION_OBLIGATORIA = {"eur_value", "fx_rate_eur_usd", "fx_rate_date", "fx_source"}
MARCA = "2026-01-02T00:00:00.000000Z"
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
            "eur_value",
            "fx_rate_eur_usd",
            "fx_rate_date",
            "fx_source",
            "fx_provider",
            "created_at",
        } <= columnas_movimiento
        assert RETIRADAS_MOVIMIENTO.isdisjoint(columnas_movimiento)
        assert "valuation_status" not in columnas_movimiento
        anulables = {
            c["name"]: c["nullable"] for c in sa.inspect(engine).get_columns("transfer_link_legs")
        }
        assert {c: anulables[c] for c in VALORACION_OBLIGATORIA} == dict.fromkeys(
            VALORACION_OBLIGATORIA, False
        )
        assert anulables["fx_provider"] is True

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


def _sembrar_origenes_y_movimientos(engine: sa.Engine) -> None:
    """Estado de la revisión a4c9: un movimiento de efectivo, uno bancario y uno on-chain en EUR."""
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO cash_movements (id, occurred_at, amount_eur, direction,"
                " updated_at, created_at) VALUES (1, '2026-01-01T23:30:00.000000Z', '100.00',"
                " 'incoming', :m, :m)"
            ),
            {"m": MARCA},
        )
        conn.execute(
            sa.text(
                "INSERT INTO bank_transactions (id, account_id, booking_date, amount_eur,"
                " currency, status, direction, fingerprint, is_duplicate, imported_at,"
                " updated_at, created_at) VALUES (1, 1, '2026-03-05', '10.00', 'EUR',"
                " 'completed', 'outgoing', 'fp-banco-1', 0, :m, :m, :m)"
            ),
            {"m": MARCA},
        )
        conn.execute(
            sa.text(
                "INSERT INTO blockchain_transactions (id, chain_id, tx_hash, log_index,"
                " block_number, block_timestamp, token_id, asset_id, wallet_id, direction,"
                " amount, confirmation_status, confirmations, updated_at, created_at)"
                " VALUES (1, 8453, '0x01', 0, 10, '2026-06-30T23:00:00.000000Z', 1, 1, 1,"
                " 'incoming', '5', 'confirmed', 3, :m, :m)"
            ),
            {"m": MARCA},
        )
        for link_id in (7, 8):
            conn.execute(
                sa.text(
                    "INSERT INTO transfer_links (id, link_date, notes, is_active, created_at,"
                    " updated_at) VALUES (:id, '2026-01-02', '', 1, :m, :m)"
                ),
                {"id": link_id, "m": MARCA},
            )
        patas = [
            (1, 7, "incoming", "cash_movement_id", 1, "EUR", "100.00"),
            (2, 7, "outgoing", "bank_transaction_id", 1, "EUR", "10.00"),
            (3, 8, "incoming", "blockchain_transaction_id", 1, "EUR", "5.00"),
        ]
        for leg_id, link_id, side, origen, origen_id, activo, valor in patas:
            conn.execute(
                sa.text(
                    f"INSERT INTO transfer_link_legs (id, link_id, side, {origen}, asset_code,"
                    " valuation_status, eur_value, created_at)"
                    " VALUES (:id, :link, :side, :oid, :activo, 'ok', :valor, :m)"
                ),
                {
                    "id": leg_id,
                    "link": link_id,
                    "side": side,
                    "oid": origen_id,
                    "activo": activo,
                    "valor": valor,
                    "m": MARCA,
                },
            )


def test_relleno_eur_usa_la_fecha_local_del_origen_y_conserva_ids(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, LIMPIEZA)
        _sembrar_origenes_y_movimientos(engine)

        command.upgrade(cfg, HEAD)

        assert _version(engine) == HEAD
        with engine.connect() as conn:
            filas = conn.execute(
                sa.text(
                    "SELECT id, link_id, side, eur_value, fx_rate_eur_usd, fx_source,"
                    " fx_rate_date FROM transfer_link_legs ORDER BY id"
                )
            ).all()
        assert [(f[0], f[1], f[2], Decimal(str(f[3]))) for f in filas] == [
            (1, 7, "incoming", Decimal("100")),
            (2, 7, "outgoing", Decimal("10")),
            (3, 8, "incoming", Decimal("5")),
        ]
        # Efectivo 2026-01-01 23:30 UTC es 2026-01-02 en Madrid; on-chain 2026-06-30 23:00 UTC
        # es 2026-07-01 en Madrid; banco usa su fecha contable tal cual.
        assert [(Decimal(str(f[4])), f[5], f[6]) for f in filas] == [
            (Decimal("1"), "eur", "2026-01-02"),
            (Decimal("1"), "eur", "2026-03-05"),
            (Decimal("1"), "eur", "2026-07-01"),
        ]
    finally:
        engine.dispose()


def test_movimiento_sin_valor_detiene_la_migracion_sin_escribir(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, LIMPIEZA)
        _sembrar_origenes_y_movimientos(engine)
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO transfer_links (id, link_date, notes, is_active, created_at,"
                    " updated_at) VALUES (9, '2026-01-02', '', 1, :m, :m)"
                ),
                {"m": MARCA},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO transfer_link_legs (id, link_id, side, blockchain_transaction_id,"
                    " asset_code, valuation_status, eur_value, created_at)"
                    " VALUES (4, 9, 'incoming', 1, 'USDC', 'pending', NULL, :m)"
                ),
                {"m": MARCA},
            )

        with pytest.raises(RuntimeError, match="sin valoración"):
            command.upgrade(cfg, HEAD)

        assert _version(engine) == LIMPIEZA
        assert "valuation_status" in _columnas(engine, "transfer_link_legs")
        with engine.connect() as conn:
            huecos = conn.execute(
                sa.text("SELECT COUNT(*) FROM transfer_link_legs WHERE fx_rate_eur_usd IS NULL")
            ).scalar_one()
        assert huecos == 4  # ninguna fila del relleno se escribió
    finally:
        engine.dispose()


def test_bajada_vuelve_a_ok_y_relaja_la_nulabilidad(settings: Settings) -> None:
    cfg = _config()
    engine = sa.create_engine(settings.database_url)
    try:
        command.upgrade(cfg, LIMPIEZA)
        _sembrar_origenes_y_movimientos(engine)
        command.upgrade(cfg, HEAD)

        command.downgrade(cfg, LIMPIEZA)

        assert _version(engine) == LIMPIEZA
        with engine.connect() as conn:
            estados = conn.execute(
                sa.text("SELECT id, valuation_status FROM transfer_link_legs ORDER BY id")
            ).all()
        assert [tuple(f) for f in estados] == [(1, "ok"), (2, "ok"), (3, "ok")]
        anulables = {
            c["name"]: c["nullable"] for c in sa.inspect(engine).get_columns("transfer_link_legs")
        }
        assert anulables["fx_source"] is True
        assert anulables["fx_rate_eur_usd"] is True
    finally:
        engine.dispose()
