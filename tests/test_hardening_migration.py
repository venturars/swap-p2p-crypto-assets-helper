"""Migración f4c9b7a2e815: CHECK de decimales exactos y huella AIS estable."""

from __future__ import annotations

import importlib.util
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


def _modulo_f4c9():
    """Carga el fichero de la migración para comparar su copia de la clave sin el módulo."""
    ruta = (
        ROOT
        / "src/crypto_manager/migrations/versions"
        / "f4c9b7a2e815_hardening_decimals_and_ais_fingerprint.py"
    )
    espec = importlib.util.spec_from_file_location("migracion_f4c9b7a2e815", ruta)
    assert espec is not None and espec.loader is not None
    modulo = importlib.util.module_from_spec(espec)
    espec.loader.exec_module(modulo)
    return modulo


def test_clave_de_la_migracion_coincide_con_el_importador() -> None:
    """Importador y migración producen la misma huella sobre payloads equivalentes (RF-02)."""
    migracion = _modulo_f4c9()
    sin_identificador = {
        "booking_date": "2026-07-02",
        "value_date": None,
        "transaction_amount": {"currency": "EUR", "amount": "12.340"},
        "credit_debit_indicator": "DEBT",
        "creditor": {"name": "Luis"},
        "remittance_information": ["Alquiler", "julio"],
    }
    sin_identificador_ni_datos = {
        "booking_date": "2026-07-03",
        "transaction_amount": {"currency": "EUR", "amount": "1E+2"},
        "credit_debit_indicator": "CRDT",
    }
    reference_vacia = {**_PAYLOAD, "entry_reference": "", "debtor": {"name": "Ana"}}
    importe_directo = {**_PAYLOAD, "transaction_amount": "300"}
    for payload in (
        _PAYLOAD,
        sin_identificador,
        sin_identificador_ni_datos,
        reference_vacia,
        importe_directo,
    ):
        assert migracion._ais_fingerprint(1, payload) == _fingerprint("enable_banking", 1, payload)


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


def test_migracion_canoniza_y_deduplica_apuntes_sin_identificador(
    settings: Settings,
) -> None:
    """Escenario 3: la clave del importador colapsa los importes equivalentes entre sí, no los
    conceptos distintos, aunque los payloads lleguen sin entry_reference."""
    base = {
        "booking_date": "2026-07-01",
        "value_date": "2026-07-01",
        "credit_debit_indicator": "CRDT",
        "debtor": {"name": "Ana"},
        "remittance_information": ["Pago P2P"],
    }
    payloads = [
        {**base, "transaction_amount": {"currency": "EUR", "amount": "300.00"}},
        {**base, "transaction_amount": {"currency": "EUR", "amount": "300"}},
        {
            **base,
            "transaction_amount": {"currency": "EUR", "amount": "300.00"},
            "remittance_information": ["Otro concepto"],
        },
    ]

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
            for index, payload in enumerate(payloads):
                conn.execute(
                    sa.text(
                        "INSERT INTO bank_transactions (account_id, booking_date, amount_eur,"
                        " currency, status, direction, fingerprint, raw_payload, is_duplicate,"
                        " imported_at, updated_at, created_at) VALUES (:account, '2026-07-01',"
                        " 300.00, 'EUR', 'completed', 'incoming', :fp, :payload, 0,"
                        " '2026-07-01T00:00:00.000000Z', '2026-07-01T00:00:00.000000Z',"
                        " '2026-07-01T00:00:00.000000Z')"
                    ),
                    {"account": account_id, "fp": f"vieja-{index}", "payload": json.dumps(payload)},
                )
    finally:
        eng.dispose()

    command.upgrade(cfg, "head")
    eng = sa.create_engine(settings.database_url)
    try:
        with eng.connect() as conn:
            filas = conn.execute(
                sa.text("SELECT fingerprint, raw_payload FROM bank_transactions ORDER BY id")
            ).fetchall()
    finally:
        eng.dispose()

    assert len(filas) == 2
    for fingerprint, raw_payload in filas:
        assert fingerprint == _fingerprint("enable_banking", 1, json.loads(raw_payload))
    assert filas[0][0] != filas[1][0]


def test_migracion_endurece_quantity_de_tax_events(settings: Settings) -> None:
    """Escenario 5: la base migrada rechaza quantity no canónica y acepta canónica o nula."""
    cfg = _config()
    command.upgrade(cfg, "head")
    eng = sa.create_engine(settings.database_url)
    insercion = (
        "INSERT INTO tax_events (tax_year, event_type, quantity, review_status,"
        " updated_at, created_at)"
        " VALUES (2026, 'venta', :quantity, 'pending', '2026-07-01T00:00:00.000000Z',"
        " '2026-07-01T00:00:00.000000Z')"
    )
    try:
        for mala in ("1e-18", "abc", "-1", ".5"):
            with pytest.raises(IntegrityError):
                with eng.begin() as conn:
                    conn.execute(sa.text(insercion), {"quantity": mala})

        with eng.begin() as conn:
            conn.execute(sa.text(insercion), {"quantity": "0.000000000000000001"})
            conn.execute(sa.text(insercion), {"quantity": None})
        with eng.connect() as conn:
            assert conn.execute(sa.text("SELECT COUNT(*) FROM tax_events")).scalar_one() == 2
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
