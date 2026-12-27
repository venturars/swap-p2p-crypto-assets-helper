"""Esquema de 17 tablas, tipos Decimal/UTC y contratos de integridad."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import Engine, Float, Numeric, UniqueConstraint, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from crypto_manager.banking.base import BankProvider
from crypto_manager.banking.revolut_statements import RevolutStatementProvider
from crypto_manager.models import (
    Asset,
    Base,
    BlockchainTransaction,
    CashMovement,
    Operation,
    Token,
    UTCDateTime,
    Wallet,
    to_madrid,
)
from crypto_manager.models.types import ExactDecimal
from crypto_manager.operations.schemas import OperationCreate
from crypto_manager.operations.service import OperationService

EXPECTED_TABLES = {
    "assets",
    "tokens",
    "wallet_networks",
    "wallet_tokens",
    "catalog_networks",
    "catalog_tokens",
    "bank_accounts",
    "counterparties",
    "operations",
    "payments",
    "bank_transactions",
    "cash_movements",
    "wallets",
    "blockchain_transactions",
    "documents",
    "tax_lots",
    "tax_events",
    "sync_history",
    "audit_log",
    "exchange_rates",
    "import_batches",
}

ABSTRACT_METHODS = {
    "connect",
    "get_accounts",
    "get_balances",
    "get_transactions",
    "sync_transactions",
    "get_connection_status",
    "disconnect",
}


def test_metadatos_tienen_21_tablas_con_fk_indices_y_unicidades() -> None:
    tables = Base.metadata.tables
    assert set(tables) == EXPECTED_TABLES
    assert len(tables) == 21

    foreign_keys = [
        fk for table in tables.values() for col in table.columns for fk in col.foreign_keys
    ]
    assert len(foreign_keys) >= 15
    assert {fk.column.table.name for fk in foreign_keys} >= {
        "operations",
        "assets",
        "wallets",
        "tokens",
        "documents",
        "bank_accounts",
    }
    indexes = [idx for table in tables.values() for idx in table.indexes]
    assert len(indexes) >= 10
    unique_constraints = [
        uc
        for table in tables.values()
        for uc in table.constraints
        if isinstance(uc, UniqueConstraint)
    ]
    assert {
        "uq_wallets_address",
        "uq_bctx_chain_hash_log",
        "uq_catalog_networks_chain_id",
        "uq_catalog_networks_name",
        "uq_catalog_tokens_chain_contract",
        "uq_catalog_tokens_asset_code",
    } <= {uc.name for uc in unique_constraints if uc.name}
    fk_catalogo = {
        fk.column.table.name for fk in tables["catalog_tokens"].columns["chain_id"].foreign_keys
    }
    assert fk_catalogo == {"catalog_networks"}
    assert sa_inspect(tables["operations"]).indexes


def test_utc_datetime_guarda_iso_utc_z_y_devuelve_aware_utc(
    engine: Engine, session: Session
) -> None:
    utc_instant = datetime(2026, 7, 15, 10, 30, 45, tzinfo=UTC)
    op = OperationService(session).create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=utc_instant,
            eur_amount=Decimal("100.00"),
        )
    )
    session.flush()
    stored = session.execute(
        text("SELECT occurred_at FROM operations WHERE id = :id"), {"id": op.id}
    ).scalar_one()
    assert isinstance(stored, str)
    assert stored.endswith("Z")
    assert stored.startswith("2026-07-15T10:30:45")

    loaded = session.get(Operation, op.id)
    assert loaded is not None
    assert loaded.occurred_at.tzinfo == UTC
    assert loaded.occurred_at == utc_instant
    madrid = to_madrid(loaded.occurred_at)
    assert madrid.tzinfo == ZoneInfo("Europe/Madrid")
    assert madrid.hour == 12

    type_dec = UTCDateTime()
    assert type_dec.process_bind_param(utc_instant, None) == "2026-07-15T10:30:45.000000Z"
    assert type_dec.process_result_value("2026-07-15T10:30:45.000000Z", None) == utc_instant


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("operations", "eur_amount"),
        ("operations", "crypto_amount"),
        ("operations", "exchange_rate"),
        ("operations", "fee_eur"),
        ("operations", "fee_crypto"),
        ("payments", "amount_eur"),
        ("bank_transactions", "amount_eur"),
        ("cash_movements", "amount_eur"),
        ("blockchain_transactions", "amount"),
        ("tax_lots", "cost_basis_eur"),
        ("tax_lots", "quantity"),
        ("tax_events", "proceeds_eur"),
        ("tax_events", "cost_basis_eur"),
        ("tax_events", "gain_loss_eur"),
        ("exchange_rates", "rate"),
    ],
)
def test_columnas_financieras_son_numeric_y_no_float(table: str, column: str) -> None:
    col = Base.metadata.tables[table].columns[column]
    assert isinstance(col.type, (Numeric, ExactDecimal))
    assert not isinstance(col.type, Float)


def test_no_hay_columnas_float_en_el_esquema() -> None:
    floats = [
        f"{table}.{col.name}"
        for table in Base.metadata.tables.values()
        for col in table.columns
        if isinstance(col.type, Float)
    ]
    assert floats == []


def test_decimal_exacto_tras_leer_de_sqlite(session: Session) -> None:
    op = OperationService(session).create_operation(
        OperationCreate(
            operation_type="sell_crypto_cash",
            occurred_at=datetime(2026, 3, 1, 8, 0, tzinfo=UTC),
            eur_amount=Decimal("1234.56"),
            crypto_amount=Decimal("1000.123456"),
            exchange_rate=Decimal("0.9234000000"),
        )
    )
    session.expire_all()
    loaded = session.get(Operation, op.id)
    assert loaded is not None
    assert isinstance(loaded.eur_amount, Decimal)
    assert loaded.eur_amount == Decimal("1234.56")
    assert loaded.crypto_amount == Decimal("1000.123456")


def _seed_wallet_and_token(session: Session) -> tuple[Asset, Token, Wallet]:
    asset = Asset(code="USDC_BASE", name="USDC Base", asset_type="crypto", decimals=6)
    token = Token(
        chain_id=8453,
        contract_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        original_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        symbol="USDC",
        decimals=6,
        asset_id=None,
        is_native_issuance=True,
    )
    wallet = Wallet(
        alias="Cartera",
        address="0x1111111111111111111111111111111111111111",
        display_address="0x1111...1111",
        is_active=True,
    )
    session.add_all([asset, token, wallet])
    session.flush()
    token.asset_id = asset.id
    session.flush()
    return asset, token, wallet


def test_constraint_unica_wallet_chain_address(session: Session) -> None:
    _seed_wallet_and_token(session)
    duplicate = Wallet(
        alias="Cartera",
        address="0x1111111111111111111111111111111111111111",
        display_address="otra",
        is_active=True,
    )
    session.add(duplicate)
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_constraint_unica_blockchain_tx_chain_hash_log(session: Session) -> None:
    asset, token, wallet = _seed_wallet_and_token(session)
    kwargs = {
        "chain_id": 8453,
        "tx_hash": "0x" + "a" * 64,
        "log_index": 3,
        "block_number": 100,
        "block_timestamp": datetime(2026, 3, 1, tzinfo=UTC),
        "token_id": token.id,
        "asset_id": asset.id,
        "wallet_id": wallet.id,
        "direction": "incoming",
        "amount": Decimal("10.000000"),
    }
    session.add(BlockchainTransaction(**kwargs))
    session.add(BlockchainTransaction(**{**kwargs, "amount": Decimal("20.000000")}))
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


@pytest.mark.parametrize("amount", [Decimal("0.00"), Decimal("-1.00")])
def test_check_cash_movement_amount_positivo(session: Session, amount: Decimal) -> None:
    session.add(
        CashMovement(
            occurred_at=datetime(2026, 3, 1, tzinfo=UTC),
            amount_eur=amount,
            direction="incoming",
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()
    session.rollback()


def test_bank_provider_expone_7_metodos_abstractos() -> None:
    assert BankProvider.__abstractmethods__ == ABSTRACT_METHODS
    with pytest.raises(TypeError):
        BankProvider()  # type: ignore[abstract]


def test_revolut_provider_sin_credenciales_ni_scraping() -> None:
    provider = RevolutStatementProvider()
    assert isinstance(provider, BankProvider)
    assert "__init__" not in RevolutStatementProvider.__dict__
    assert provider.__dict__ == {}
    assert not hasattr(provider, "username")
    assert not hasattr(provider, "password")
    assert not hasattr(provider, "api_key")
    assert not hasattr(provider, "token")
    assert provider.get_connection_status() == {
        "provider": "revolut",
        "status": "phase_3_pending",
        "connected": False,
    }
    for method_name in ABSTRACT_METHODS - {"get_connection_status"}:
        with pytest.raises(NotImplementedError):
            getattr(provider, method_name)()
    from pathlib import Path

    with pytest.raises(NotImplementedError):
        provider.import_file(Path("extracto.csv"))
