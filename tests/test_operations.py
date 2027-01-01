"""Casos de uso de operaciones, efectivo y resumen contable con auditoría."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import (
    Asset,
    AuditLog,
    BankAccount,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    Operation,
    Token,
    Wallet,
)
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementUpdate,
    OperationCreate,
    OperationUpdate,
)


def _operation_data(**overrides: object) -> OperationCreate:
    payload: dict[str, object] = {
        "operation_type": "buy_crypto_eur",
        "status": "pending",
        "occurred_at": datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
        "eur_amount": Decimal("250.75"),
        "crypto_amount": Decimal("250.750000"),
        "description": "Compra P2P de pruebas",
    }
    payload.update(overrides)
    return OperationCreate(**payload)


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("eur_amount", Decimal("10.999")),
        ("fee_eur", Decimal("0.001")),
        ("exchange_rate", Decimal("1.12345678901")),
        ("commission_pct", Decimal("0.9999999")),
    ],
)
def test_esquemas_rechazan_mas_decimales_que_la_columna(campo: str, valor: Decimal) -> None:
    """SQLite no impone escala: el esquema rechaza valores que se leerían redondeados."""
    with pytest.raises(ValidationError, match="decimales"):
        _operation_data(**{campo: valor})
    with pytest.raises(ValidationError, match="decimales"):
        OperationUpdate(**{campo: valor})


def _audits(session: Session, entity_type: str, entity_id: str) -> list[AuditLog]:
    session.flush()
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
            .order_by(AuditLog.id)
        ).all()
    )


def _seed_bank_transaction(session: Session) -> BankTransaction:
    account = BankAccount(provider="revolut", external_account_id="acc-1", name="Revolut EUR")
    session.add(account)
    session.flush()
    tx = BankTransaction(
        account_id=account.id,
        booking_date=datetime(2026, 6, 10).date(),
        amount_eur=Decimal("250.75"),
        direction="outgoing",
        fingerprint="fp-1",
    )
    session.add(tx)
    session.flush()
    return tx


def _seed_blockchain_transaction(session: Session) -> BlockchainTransaction:
    asset = Asset(code="USDC_BASE", name="USDC Base", asset_type="crypto", decimals=6)
    token = Token(
        chain_id=8453,
        contract_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        original_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        symbol="USDC",
        decimals=6,
        is_native_issuance=True,
    )
    wallet = Wallet(
        alias="Cartera",
        address="0x2222222222222222222222222222222222222222",
        display_address="0x2222...2222",
        is_active=True,
    )
    session.add_all([asset, token, wallet])
    session.flush()
    token.asset_id = asset.id
    session.flush()
    tx = BlockchainTransaction(
        chain_id=8453,
        tx_hash="0x" + "b" * 64,
        log_index=0,
        block_number=42,
        block_timestamp=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
        token_id=token.id,
        asset_id=asset.id,
        wallet_id=wallet.id,
        direction="incoming",
        amount=Decimal("250.750000"),
    )
    session.add(tx)
    session.flush()
    return tx


def test_create_operation_genera_uuid_guarda_decimal_y_audita(
    services: SimpleNamespace, session: Session
) -> None:
    op = services.operations.create_operation(_operation_data())
    assert UUID(op.id)
    session.expire_all()
    loaded = session.get(Operation, op.id)
    assert loaded is not None
    assert isinstance(loaded.eur_amount, Decimal)
    assert loaded.eur_amount == Decimal("250.75")
    assert isinstance(loaded.crypto_amount, Decimal)
    assert loaded.crypto_amount == Decimal("250.750000")
    entries = _audits(session, "operation", op.id)
    assert len(entries) == 1
    assert entries[0].action == "create"
    assert entries[0].before_json is None
    assert entries[0].after_json is not None
    assert entries[0].after_json["eur_amount"] == "250.75"
    assert entries[0].after_json["id"] == op.id


def test_schemas_rechazan_float() -> None:
    with pytest.raises(ValidationError):
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=datetime(2026, 6, 10, tzinfo=UTC),
            eur_amount=12.34,  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError):
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, tzinfo=UTC),
            amount_eur=10.5,  # type: ignore[arg-type]
            direction="incoming",
        )


def test_update_operation_conserva_original_y_deja_before_after(
    services: SimpleNamespace, session: Session
) -> None:
    op = services.operations.create_operation(_operation_data())
    original_id = op.id
    services.operations.update_operation(
        op.id,
        OperationUpdate(status="completed", eur_amount=Decimal("260.00")),
        reason="Conciliación",
    )
    session.flush()
    session.expire_all()
    assert session.get(Operation, original_id) is not None
    updated = session.get(Operation, original_id)
    assert updated is not None
    assert updated.status == "completed"
    assert updated.eur_amount == Decimal("260.00")
    assert updated.description == "Compra P2P de pruebas"
    entries = _audits(session, "operation", op.id)
    assert len(entries) == 2
    assert entries[1].action == "update"
    assert entries[1].before_json is not None and entries[1].after_json is not None
    assert entries[1].before_json["status"] == "pending"
    assert entries[1].after_json["status"] == "completed"
    assert entries[1].before_json["eur_amount"] == "250.75"
    assert entries[1].after_json["eur_amount"] == "260.00"
    assert entries[1].reason == "Conciliación"


def test_link_bank_transaction_vincula_sin_borrar_y_audita(
    services: SimpleNamespace, session: Session
) -> None:
    op = services.operations.create_operation(_operation_data())
    tx = _seed_bank_transaction(session)
    linked = services.operations.link_bank_transaction(op.id, tx.id, reason="Coincidencia")
    session.flush()
    assert linked.operation_id == op.id
    assert session.get(BankTransaction, tx.id) is not None
    entries = _audits(session, "bank_transaction", str(tx.id))
    assert len(entries) == 1
    assert entries[0].action == "link"
    assert entries[0].before_json is not None and entries[0].after_json is not None
    assert entries[0].before_json["operation_id"] is None
    assert entries[0].after_json["operation_id"] == op.id


def test_link_blockchain_transaction_vincula_sin_borrar_y_audita(
    services: SimpleNamespace, session: Session
) -> None:
    op = services.operations.create_operation(_operation_data())
    tx = _seed_blockchain_transaction(session)
    linked = services.operations.link_blockchain_transaction(op.id, tx.id)
    session.flush()
    assert linked.operation_id == op.id
    assert session.get(BlockchainTransaction, tx.id) is not None
    entries = _audits(session, "blockchain_transaction", str(tx.id))
    assert len(entries) == 1
    assert entries[0].action == "link"
    assert entries[0].before_json is not None and entries[0].after_json is not None
    assert entries[0].before_json["operation_id"] is None
    assert entries[0].after_json["operation_id"] == op.id


def test_list_operations_filtra_por_tipo_estado_fecha_y_texto(
    services: SimpleNamespace,
) -> None:
    services.operations.create_operation(
        _operation_data(
            operation_type="buy_crypto_eur",
            status="completed",
            occurred_at=datetime(2026, 6, 1, 10, tzinfo=UTC),
            description="Primera compra",
            notes="Referencia ALFA",
        )
    )
    services.operations.create_operation(
        _operation_data(
            operation_type="sell_crypto_cash",
            status="pending",
            occurred_at=datetime(2026, 6, 15, 10, tzinfo=UTC),
            description="Segunda venta",
            tax_notes="Revisar BETA",
        )
    )
    assert len(services.operations.list_operations(operation_type="sell_crypto_cash")) == 1
    assert len(services.operations.list_operations(status="completed")) == 1
    assert (
        len(
            services.operations.list_operations(
                date_from=datetime(2026, 6, 10, tzinfo=UTC),
                date_to=datetime(2026, 6, 20, tzinfo=UTC),
            )
        )
        == 1
    )
    assert len(services.operations.list_operations(text="ALFA")) == 1
    assert len(services.operations.list_operations(text="beta")) == 1
    assert len(services.operations.list_operations(filters={"status": "pending"})) == 1


def test_cash_service_movimientos_saldo_decimal_y_auditoria(
    services: SimpleNamespace, session: Session
) -> None:
    momento = datetime(2026, 6, 5, 12, tzinfo=UTC)
    entrada = services.cash.add_movement(
        CashMovementCreate(
            occurred_at=momento,
            amount_eur=Decimal("1500.50"),
            direction="incoming",
            description="Entrada inicial",
        )
    )
    salida = services.cash.add_movement(
        CashMovementCreate(
            occurred_at=momento + timedelta(hours=1),
            amount_eur=Decimal("200.25"),
            direction="outgoing",
            description="Entrega parcial",
        )
    )
    balance = services.cash.cash_balance()
    assert isinstance(balance, Decimal)
    assert balance == Decimal("1300.25")
    assert isinstance(session.get(CashMovement, salida.id).amount_eur, Decimal)

    services.cash.update_movement(
        entrada.id,
        CashMovementUpdate(description="Entrada rectificada"),
        reason="Corrección de concepto",
    )
    entries = _audits(session, "cash_movement", str(entrada.id))
    assert [e.action for e in entries] == ["create", "update"]
    assert entries[1].before_json is not None and entries[1].after_json is not None
    assert entries[1].before_json["description"] == "Entrada inicial"
    assert entries[1].after_json["description"] == "Entrada rectificada"


def test_accounting_dashboard_summary_claves_saldos_y_contadores(
    services: SimpleNamespace, session: Session
) -> None:
    now = datetime.now(UTC)
    services.cash.add_movement(
        CashMovementCreate(
            occurred_at=now,
            amount_eur=Decimal("500.00"),
            direction="incoming",
        )
    )
    services.operations.create_operation(_operation_data(occurred_at=now))
    services.operations.create_operation(
        _operation_data(occurred_at=now, operation_type="sell_crypto_eur")
    )
    services.operations.create_operation(
        _operation_data(occurred_at=datetime(2020, 1, 1, tzinfo=UTC))
    )
    bank_tx = _seed_bank_transaction(session)
    chain_tx = _seed_blockchain_transaction(session)
    session.flush()

    summary = services.accounting.dashboard_summary()
    required = {
        "eur_revolut_balance",
        "eur_cash_balance",
        "operations_this_month",
        "unmatched_movements",
        "last_sync_status",
    }
    assert required <= set(summary)
    for key in (
        "eur_revolut_balance",
        "eur_cash_balance",
    ):
        assert isinstance(summary[key], Decimal)
    assert summary["eur_cash_balance"] == Decimal("500.00")
    assert summary["operations_this_month"] == 2
    assert summary["unmatched_movements"] == {
        "bank_transactions": 1,
        "blockchain_transactions": 1,
    }
    services.operations.link_bank_transaction(
        services.operations.list_operations()[0].id, bank_tx.id
    )
    services.operations.link_blockchain_transaction(
        services.operations.list_operations()[0].id, chain_tx.id
    )
    assert services.accounting.dashboard_summary()["unmatched_movements"] == {
        "bank_transactions": 0,
        "blockchain_transactions": 0,
    }


def test_saldo_por_acto_y_red_soporta_multiples_activos_y_18_decimales(
    services: SimpleNamespace, session: Session
) -> None:
    from crypto_manager.config.constants import ASSET_USDC_BASE

    _seed_blockchain_transaction(session)
    otro = Asset(code="OTRO_TOKEN", name="Otro activo", asset_type="crypto", decimals=18)
    otro_token = Token(
        chain_id=1,
        contract_address="0x" + "c" * 40,
        original_address="0x" + "c" * 40,
        symbol="OTRO",
        decimals=18,
        is_native_issuance=False,
    )
    wallet = Wallet(
        alias="Cartera",
        address="0x" + "3" * 40,
        display_address="0x" + "3" * 40,
        is_active=True,
    )
    session.add_all([otro, otro_token, wallet])
    session.flush()
    otro_token.asset_id = otro.id
    session.flush()
    session.add(
        BlockchainTransaction(
            chain_id=1,
            tx_hash="0x" + "e" * 64,
            log_index=0,
            block_number=1,
            block_timestamp=datetime(2026, 6, 10, tzinfo=UTC),
            token_id=otro_token.id,
            asset_id=otro.id,
            wallet_id=wallet.id,
            direction="incoming",
            amount=Decimal("0.123456789012345678"),
        )
    )
    session.commit()
    summary = services.accounting.dashboard_summary()
    assert summary["crypto_balances"][ASSET_USDC_BASE]["total"] == Decimal("250.750000")
    assert summary["crypto_balances"]["OTRO_TOKEN"]["total"] == Decimal("0.123456789012345678")
