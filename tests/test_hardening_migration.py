"""Migración f4c9b7a2e815: CHECK de decimales exactos y huella AIS estable."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.exc import IntegrityError

from crypto_manager.banking.enable_banking import _fingerprint
from crypto_manager.config.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
ANTERIOR = "d8f3a6c2e917"

_PAYLOAD = {
    "entry_reference": "ref-unico",
    "booking_date": "2026-07-01",
    "value_date": "2026-07-01",
    "transaction_amount": {"currency": "EUR", "amount": "300.00"},
    "credit_debit_indicator": "CRDT",
    "status": "BOOK",
}


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def test_migracion_deduplica_ais_y_endurece_decimales(settings: Settings) -> None:
    """La huella estable elimina el duplicado por desplazamiento y el CHECK rechaza texto basura."""
    cfg = _config()
    command.upgrade(cfg, ANTERIOR)
    eng = sa.create_engine(settings.database_url)
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO bank_accounts (provider, external_account_id, name, currency,"
                    " is_active, created_at) VALUES ('enable_banking', 'uid-1', 'Revolut', 'EUR',"
                    " 1, '2026-01-01T00:00:00.000000Z')"
                )
            )
            account_id = conn.execute(sa.text("SELECT id FROM bank_accounts")).scalar_one()
            for old_fp in ("vieja-0", "vieja-1"):
                conn.execute(
                    sa.text(
                        "INSERT INTO bank_transactions (account_id, booking_date, amount_eur,"
                        " currency, status, direction, fingerprint, raw_payload, is_duplicate,"
                        " imported_at, updated_at, created_at) VALUES (:account, '2026-07-01',"
                        " 300.00, 'EUR', 'completed', 'incoming', :fp, :payload, 0,"
                        " '2026-07-01T00:00:00.000000Z', '2026-07-01T00:00:00.000000Z',"
                        " '2026-07-01T00:00:00.000000Z')"
                    ),
                    {"account": account_id, "fp": old_fp, "payload": json.dumps(_PAYLOAD)},
                )
                tx_id = conn.execute(sa.text("SELECT last_insert_rowid()")).scalar_one()
                conn.execute(
                    sa.text(
                        "INSERT INTO audit_log (entity_type, entity_id, action, actor, created_at)"
                        " VALUES ('bank_transaction', :tx_id, 'create', 'local_user',"
                        " '2026-07-01T00:00:00.000000Z')"
                    ),
                    {"tx_id": str(tx_id)},
                )
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = sa.create_engine(settings.database_url)
    try:
        with eng.connect() as conn:
            filas = conn.execute(
                sa.text("SELECT id, fingerprint FROM bank_transactions")
            ).fetchall()
            assert len(filas) == 1
            assert filas[0][1] == _fingerprint("enable_banking", 1, _PAYLOAD)
            assert conn.execute(
                sa.text("SELECT entity_id FROM audit_log WHERE entity_type = 'bank_transaction'")
            ).scalars().all() == ["1"]
            assert conn.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one() == ("a7e1c3d9b502")

        for malo in ("abc", "1e-18", "-1", ".5"):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(
                        sa.text(
                            "INSERT INTO operations (id, operation_type, status, occurred_at,"
                            " crypto_amount, tax_classification, updated_at, created_at)"
                            " VALUES ('op-test', 'other', 'pending',"
                            " '2026-07-01T00:00:00.000000Z', :amount, 'unclassified',"
                            " '2026-07-01T00:00:00.000000Z', '2026-07-01T00:00:00.000000Z')"
                        ),
                        {"amount": malo},
                    )

        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO assets (code, name, asset_type, decimals, created_at)"
                    " VALUES ('TST', 'Test', 'crypto', 18, '2026-07-01T00:00:00.000000Z')"
                )
            )
            conn.execute(
                sa.text(
                    "INSERT INTO tax_lots (asset_id, acquisition_date, quantity,"
                    " remaining_quantity, cost_basis_eur, fee_eur, status, updated_at, created_at)"
                    " VALUES (1, '2026-07-01T00:00:00.000000Z', '0.000000000000000001',"
                    " '0.000000000000000001', 1.00, 0.00, 'open',"
                    " '2026-07-01T00:00:00.000000Z', '2026-07-01T00:00:00.000000Z')"
                )
            )
            cantidad = conn.execute(sa.text("SELECT quantity FROM tax_lots")).scalar_one()
            assert cantidad == "0.000000000000000001"
    finally:
        eng.dispose()


def test_migracion_a7e1_enmascara_clave_rpc_en_auditoria_y_crea_retention_blocks(
    settings: Settings,
) -> None:
    """La migración de retirada de claves de auditoría no recupera la clave y crea retention_blocks."""
    cfg = _config()
    command.upgrade(cfg, "f4c9b7a2e815")
    eng = sa.create_engine(settings.database_url)
    secreto = "clave-secreta-rpc-987654"
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO audit_log (entity_type, entity_id, action, actor,"
                    " before_json, after_json, created_at)"
                    " VALUES ('catalog_network', '8453', 'create', 'local_user', NULL,"
                    " :payload, '2026-01-01T00:00:00.000000Z')"
                ),
                {"payload": json.dumps({"rpc_url": f"https://base.gateway.tenderly.co/{secreto}"})},
            )
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = sa.create_engine(settings.database_url)
    try:
        with eng.connect() as conn:
            filas = (
                conn.execute(
                    sa.text(
                        "SELECT after_json FROM audit_log WHERE entity_type = 'catalog_network'"
                    )
                )
                .scalars()
                .all()
            )
            assert [json.loads(f) for f in filas] == [
                {"rpc_url": "https://base.gateway.tenderly.co/…"}
            ]
            assert secreto not in " ".join(filas)
            assert "retention_blocks" in sa.inspect(eng).get_table_names()
    finally:
        eng.dispose()
