"""Entidades ORM del dominio: activos, operaciones, banca, blockchain y fiscalidad."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from crypto_manager.models.base import Base
from crypto_manager.models.types import ExactDecimal, UTCDateTime, utcnow


class Asset(Base):
    __tablename__ = "assets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    asset_type: Mapped[str] = mapped_column(String(32), nullable=False)
    decimals: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    economic_group: Mapped[str | None] = mapped_column(String(64), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    tokens: Mapped[list[Token]] = relationship(back_populates="asset")
    tax_lots: Mapped[list[TaxLot]] = relationship(back_populates="asset")


class Token(Base):
    __tablename__ = "tokens"
    __table_args__ = (
        UniqueConstraint("chain_id", "contract_address", name="uq_tokens_chain_contract"),
        CheckConstraint("decimals >= 0", name="decimals_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_id: Mapped[int] = mapped_column(Integer, nullable=False)
    contract_address: Mapped[str] = mapped_column(String(42), nullable=False)
    original_address: Mapped[str] = mapped_column(String(42), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    decimals: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    is_native_issuance: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    asset: Mapped[Asset | None] = relationship(back_populates="tokens")
    blockchain_transactions: Mapped[list[BlockchainTransaction]] = relationship(
        back_populates="token"
    )


class BankAccount(Base):
    __tablename__ = "bank_accounts"
    __table_args__ = (
        UniqueConstraint("provider", "external_account_id", name="uq_provider_external"),
        Index(
            "uq_bank_accounts_provider_external_partial",
            "provider",
            "external_account_id",
            unique=True,
            sqlite_where=text("external_account_id IS NOT NULL"),
            postgresql_where=text("external_account_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    external_account_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    iban_last4: Mapped[str | None] = mapped_column(String(4), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    bank_transactions: Mapped[list[BankTransaction]] = relationship(back_populates="account")


class Counterparty(Base):
    __tablename__ = "counterparties"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    reference: Mapped[str | None] = mapped_column(String(128), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), default="individual", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    operations: Mapped[list[Operation]] = relationship(back_populates="counterparty")


class Operation(Base):
    __tablename__ = "operations"
    __table_args__ = (
        Index("ix_operations_occurred_at", "occurred_at"),
        Index("ix_operations_operation_type", "operation_type"),
        Index("ix_operations_status", "status"),
        CheckConstraint("eur_amount IS NULL OR eur_amount >= 0", name="eur_amount_non_negative"),
        CheckConstraint(
            "crypto_amount IS NULL OR crypto_amount >= 0", name="crypto_amount_non_negative"
        ),
        CheckConstraint("fee_eur IS NULL OR fee_eur >= 0", name="fee_eur_non_negative"),
        CheckConstraint("fee_crypto IS NULL OR fee_crypto >= 0", name="fee_crypto_non_negative"),
        CheckConstraint(
            "commission_pct IS NULL OR (commission_pct >= 0 AND commission_pct < 1)",
            name="commission_pct_range",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    operation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    eur_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    crypto_amount: Mapped[Decimal | None] = mapped_column(ExactDecimal(64), nullable=True)
    asset_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    exchange_rate: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    fee_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    fee_crypto: Mapped[Decimal | None] = mapped_column(ExactDecimal(64), nullable=True)
    commission_pct: Mapped[Decimal | None] = mapped_column(Numeric(10, 6), nullable=True)
    counterparty_id: Mapped[int | None] = mapped_column(
        ForeignKey("counterparties.id"), nullable=True
    )
    tax_classification: Mapped[str] = mapped_column(
        String(64), default="unclassified", nullable=False
    )
    tax_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset: Mapped[Asset | None] = relationship()
    counterparty: Mapped[Counterparty | None] = relationship(back_populates="operations")
    payments: Mapped[list[Payment]] = relationship(back_populates="operation")
    bank_transactions: Mapped[list[BankTransaction]] = relationship(back_populates="operation")
    blockchain_transactions: Mapped[list[BlockchainTransaction]] = relationship(
        back_populates="operation"
    )
    cash_movements: Mapped[list[CashMovement]] = relationship(back_populates="operation")
    documents: Mapped[list[Document]] = relationship(back_populates="operation")
    tax_events: Mapped[list[TaxEvent]] = relationship(back_populates="operation")


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("direction IN ('incoming', 'outgoing')", name="direction_valid"),
        CheckConstraint("amount_eur >= 0", name="amount_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    bank_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_transactions.id"), nullable=True
    )
    cash_movement_id: Mapped[int | None] = mapped_column(
        ForeignKey("cash_movements.id"), nullable=True
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    external_payment_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    operation: Mapped[Operation | None] = relationship(back_populates="payments")
    bank_transaction: Mapped[BankTransaction | None] = relationship(back_populates="payments")
    cash_movement: Mapped[CashMovement | None] = relationship(back_populates="payments")


class BankTransaction(Base):
    __tablename__ = "bank_transactions"
    __table_args__ = (
        Index("uq_bank_transactions_fingerprint", "fingerprint", unique=True),
        Index("ix_bank_transactions_booking_date", "booking_date"),
        Index("ix_bank_transactions_classification", "classification"),
        CheckConstraint("status IN ('completed', 'pending')", name="status_valid"),
        CheckConstraint("direction IN ('incoming', 'outgoing')", name="direction_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("bank_accounts.id"), nullable=False)
    import_batch_id: Mapped[int | None] = mapped_column(
        ForeignKey("import_batches.id"), nullable=True
    )
    booking_date: Mapped[date] = mapped_column(Date, nullable=False)
    value_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    counterparty_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    counterparty_iban_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), default="EUR", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    direction: Mapped[str] = mapped_column(String(16), default="incoming", nullable=False)
    classification: Mapped[str | None] = mapped_column(String(64), nullable=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    is_duplicate: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    account: Mapped[BankAccount] = relationship(back_populates="bank_transactions")
    import_batch: Mapped[ImportBatch | None] = relationship(back_populates="bank_transactions")
    operation: Mapped[Operation | None] = relationship(back_populates="bank_transactions")
    documents: Mapped[list[Document]] = relationship(back_populates="bank_transaction")
    payments: Mapped[list[Payment]] = relationship(back_populates="bank_transaction")


class CashMovement(Base):
    __tablename__ = "cash_movements"
    __table_args__ = (
        Index("ix_cash_movements_occurred_at", "occurred_at"),
        CheckConstraint("direction IN ('incoming', 'outgoing')", name="direction_valid"),
        CheckConstraint("amount_eur > 0", name="amount_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    amount_eur: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    counterparty_reference: Mapped[str | None] = mapped_column(String(255), nullable=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    document_id: Mapped[str | None] = mapped_column(ForeignKey("documents.id"), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    operation: Mapped[Operation | None] = relationship(back_populates="cash_movements")
    document: Mapped[Document | None] = relationship(back_populates="cash_movements")
    payments: Mapped[list[Payment]] = relationship(back_populates="cash_movement")


class Wallet(Base):
    """Cartera propia: una dirección EVM con alias, redes y tokens seguidos."""

    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint("address", name="uq_wallets_address"),
        CheckConstraint("address = lower(address)", name="address_lowercase"),
        Index("ix_wallets_blocked_until", "blocked_until"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    alias: Mapped[str] = mapped_column(String(128), nullable=False)
    address: Mapped[str] = mapped_column(String(42), nullable=False)
    display_address: Mapped[str] = mapped_column(String(42), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    deactivated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    blocked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    networks: Mapped[list[WalletNetwork]] = relationship(
        back_populates="wallet", cascade="all, delete-orphan"
    )
    tokens: Mapped[list[WalletToken]] = relationship(
        back_populates="wallet", cascade="all, delete-orphan"
    )
    blockchain_transactions: Mapped[list[BlockchainTransaction]] = relationship(
        back_populates="wallet"
    )


class WalletNetwork(Base):
    """Red en la que una cartera tiene actividad registrada."""

    __tablename__ = "wallet_networks"
    __table_args__ = (
        UniqueConstraint("wallet_id", "chain_id", name="uq_wallet_networks_wallet_chain"),
        CheckConstraint("chain_id > 0", name="chain_id_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False)
    chain_id: Mapped[int] = mapped_column(Integer, nullable=False)

    wallet: Mapped[Wallet] = relationship(back_populates="networks")


class WalletToken(Base):
    """Token que una cartera sigue en su red; la red se valida en el servicio."""

    __tablename__ = "wallet_tokens"
    __table_args__ = (
        UniqueConstraint("wallet_id", "token_id", name="uq_wallet_tokens_wallet_token"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"), nullable=False)

    wallet: Mapped[Wallet] = relationship(back_populates="tokens")
    token: Mapped[Token] = relationship()


class CatalogNetwork(Base):
    """Red del catálogo: datos públicos de la red, sin URL de RPC (solo el nombre de variable)."""

    __tablename__ = "catalog_networks"
    __table_args__ = (
        UniqueConstraint("chain_id", name="uq_catalog_networks_chain_id"),
        UniqueConstraint("name", name="uq_catalog_networks_name"),
        CheckConstraint("chain_id > 0", name="chain_id_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_id: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(32), nullable=False)
    explorer_url: Mapped[str] = mapped_column(String(255), nullable=False)
    rpc_url: Mapped[str] = mapped_column(String(500), nullable=False)
    sync_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class CatalogToken(Base):
    """Token del catálogo: contrato ERC-20 aceptado en una red del catálogo."""

    __tablename__ = "catalog_tokens"
    __table_args__ = (
        UniqueConstraint("chain_id", "contract_address", name="uq_catalog_tokens_chain_contract"),
        UniqueConstraint("asset_code", name="uq_catalog_tokens_asset_code"),
        CheckConstraint("chain_id > 0", name="chain_id_positive"),
        CheckConstraint("decimals >= 0", name="decimals_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_id: Mapped[int] = mapped_column(
        ForeignKey("catalog_networks.chain_id"), nullable=False, index=True
    )
    contract_address: Mapped[str] = mapped_column(String(42), nullable=False)
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    decimals: Mapped[int] = mapped_column(Integer, nullable=False)
    asset_code: Mapped[str] = mapped_column(String(32), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )


class BlockchainTransaction(Base):
    __tablename__ = "blockchain_transactions"
    __table_args__ = (
        UniqueConstraint("chain_id", "tx_hash", "log_index", name="uq_bctx_chain_hash_log"),
        Index("ix_bctx_chain_block", "chain_id", "block_number"),
        Index("ix_bctx_wallet_id", "wallet_id"),
        Index("ix_bctx_block_timestamp", "block_timestamp"),
        CheckConstraint("amount >= 0", name="amount_non_negative"),
        CheckConstraint("direction IN ('incoming', 'outgoing')", name="direction_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chain_id: Mapped[int] = mapped_column(Integer, nullable=False)
    tx_hash: Mapped[str] = mapped_column(String(66), nullable=False)
    log_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_number: Mapped[int] = mapped_column(Integer, nullable=False)
    block_timestamp: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    token_id: Mapped[int] = mapped_column(ForeignKey("tokens.id"), nullable=False)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), nullable=False)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    from_address: Mapped[str | None] = mapped_column(String(42), nullable=True)
    to_address: Mapped[str | None] = mapped_column(String(42), nullable=True)
    amount: Mapped[Decimal] = mapped_column(ExactDecimal(64), nullable=False)
    confirmation_status: Mapped[str] = mapped_column(
        String(32), default="confirmed", nullable=False
    )
    confirmations: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reorged_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    raw_payload: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    token: Mapped[Token] = relationship(back_populates="blockchain_transactions")
    asset: Mapped[Asset] = relationship()
    wallet: Mapped[Wallet] = relationship(back_populates="blockchain_transactions")
    operation: Mapped[Operation | None] = relationship(back_populates="blockchain_transactions")
    tax_lots: Mapped[list[TaxLot]] = relationship(back_populates="source_blockchain_tx")
    tax_events: Mapped[list[TaxEvent]] = relationship(back_populates="disposal_blockchain_tx")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    bank_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_transactions.id"), nullable=True, index=True
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    internal_filename: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    operation: Mapped[Operation | None] = relationship(back_populates="documents")
    bank_transaction: Mapped[BankTransaction | None] = relationship(back_populates="documents")
    cash_movements: Mapped[list[CashMovement]] = relationship(back_populates="document")


class TaxLot(Base):
    __tablename__ = "tax_lots"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="quantity_positive"),
        CheckConstraint("remaining_quantity >= 0", name="remaining_non_negative"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), nullable=False)
    acquisition_date: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(38, 6), nullable=False)
    remaining_quantity: Mapped[Decimal] = mapped_column(Numeric(38, 6), nullable=False)
    cost_basis_eur: Mapped[Decimal] = mapped_column(Numeric(20, 2), nullable=False)
    fee_eur: Mapped[Decimal] = mapped_column(
        Numeric(20, 2), default=Decimal("0.00"), nullable=False
    )
    fx_rate_eur_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    fx_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fx_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_operation_id: Mapped[str | None] = mapped_column(
        ForeignKey("operations.id"), nullable=True
    )
    source_blockchain_tx_id: Mapped[int | None] = mapped_column(
        ForeignKey("blockchain_transactions.id"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    asset: Mapped[Asset] = relationship(back_populates="tax_lots")
    source_blockchain_tx: Mapped[BlockchainTransaction | None] = relationship(
        back_populates="tax_lots"
    )
    tax_events: Mapped[list[TaxEvent]] = relationship(back_populates="acquisition_lot")


class TaxEvent(Base):
    __tablename__ = "tax_events"
    __table_args__ = (Index("ix_tax_events_tax_year", "tax_year"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tax_year: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    operation_id: Mapped[str | None] = mapped_column(ForeignKey("operations.id"), nullable=True)
    acquisition_lot_id: Mapped[int | None] = mapped_column(ForeignKey("tax_lots.id"), nullable=True)
    disposal_blockchain_tx_id: Mapped[int | None] = mapped_column(
        ForeignKey("blockchain_transactions.id"), nullable=True
    )
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(38, 6), nullable=True)
    proceeds_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    cost_basis_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    fee_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    gain_loss_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    fx_rate_eur_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    fx_source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fx_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    methodology: Mapped[str | None] = mapped_column(String(128), nullable=True)
    explanation: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    review_status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    operation: Mapped[Operation | None] = relationship(back_populates="tax_events")
    acquisition_lot: Mapped[TaxLot | None] = relationship(back_populates="tax_events")
    disposal_blockchain_tx: Mapped[BlockchainTransaction | None] = relationship(
        back_populates="tax_events"
    )


class SyncHistory(Base):
    __tablename__ = "sync_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target: Mapped[str | None] = mapped_column(String(128), nullable=True)
    start_block: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_block: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    records_inserted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    checkpoint: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (
        Index("ix_audit_log_entity", "entity_type", "entity_id"),
        Index("ix_audit_log_created_at", "created_at"),
        Index("ix_audit_log_blocked_until", "blocked_until"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="local_user", nullable=False)
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Fila bloqueada hasta esta fecha (bloqueo RGPD): no se lee salvo puesta a disposición.
    blocked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class ExchangeRate(Base):
    __tablename__ = "exchange_rates"
    __table_args__ = (
        UniqueConstraint(
            "rate_date", "base_currency", "quote_currency", "source", name="uq_rate_day_pair_source"
        ),
        CheckConstraint("rate > 0", name="rate_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    rate_date: Mapped[date] = mapped_column(Date, nullable=False)
    base_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    quote_currency: Mapped[str] = mapped_column(String(8), nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(20, 10), nullable=False)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)


class ImportBatch(Base):
    __tablename__ = "import_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_file: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_format: Mapped[str | None] = mapped_column(String(16), nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    inserted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)

    bank_transactions: Mapped[list[BankTransaction]] = relationship(back_populates="import_batch")


class TransferLink(Base):
    """Enlace de dos patas: entrada y salida que describen una misma transferencia."""

    __tablename__ = "transfer_links"
    __table_args__ = (
        Index("ix_transfer_links_link_date", "link_date"),
        Index("ix_transfer_links_is_active", "is_active"),
        CheckConstraint("link_kind IN ('own_transfer', 'p2p')", name="link_kind_valid"),
        CheckConstraint("fee_mode IN ('fixed_eur', 'pct_outgoing')", name="fee_mode_valid"),
        CheckConstraint("fee_value >= 0", name="fee_value_non_negative"),
        CheckConstraint(
            "fee_mode <> 'pct_outgoing' OR fee_value < 1",
            name="fee_pct_range",
        ),
        CheckConstraint("fee_eur IS NULL OR fee_eur >= 0", name="fee_eur_non_negative"),
        CheckConstraint(
            "(link_kind = 'own_transfer' AND counterparty_id IS NULL)"
            " OR (link_kind = 'p2p' AND counterparty_id IS NOT NULL)",
            name="counterparty_by_kind",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    counterparty_id: Mapped[int | None] = mapped_column(
        ForeignKey("counterparties.id"), nullable=True
    )
    link_date: Mapped[date] = mapped_column(Date, nullable=False)
    fee_mode: Mapped[str] = mapped_column(String(16), default="fixed_eur", nullable=False)
    fee_value: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal("0"), nullable=False)
    # EUR efectivo de la comisión; nulo mientras la pata de salida esté pendiente.
    fee_eur: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    deactivated_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=utcnow, onupdate=utcnow, nullable=False
    )

    counterparty: Mapped[Counterparty | None] = relationship()
    legs: Mapped[list[TransferLinkLeg]] = relationship(back_populates="link")


class TransferLinkLeg(Base):
    """Pata de un enlace: un movimiento de entrada o de salida con su importe enlazado."""

    __tablename__ = "transfer_link_legs"
    __table_args__ = (
        UniqueConstraint("link_id", "side", name="uq_transfer_link_legs_link_side"),
        CheckConstraint("side IN ('incoming', 'outgoing')", name="side_valid"),
        CheckConstraint("valuation_status IN ('ok', 'pending')", name="valuation_status_valid"),
        CheckConstraint(
            "valuation_status = 'pending' OR eur_value IS NOT NULL",
            name="ok_has_eur_value",
        ),
        CheckConstraint(
            "CASE WHEN bank_transaction_id IS NULL THEN 0 ELSE 1 END"
            " + CASE WHEN cash_movement_id IS NULL THEN 0 ELSE 1 END"
            " + CASE WHEN blockchain_transaction_id IS NULL THEN 0 ELSE 1 END = 1",
            name="one_source",
        ),
        CheckConstraint(
            "fx_rate_eur_usd IS NULL OR fx_rate_eur_usd > 0",
            name="fx_rate_positive",
        ),
        CheckConstraint("usd_price IS NULL OR usd_price > 0", name="usd_price_positive"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    link_id: Mapped[int] = mapped_column(ForeignKey("transfer_links.id"), nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)
    bank_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("bank_transactions.id"), nullable=True
    )
    cash_movement_id: Mapped[int | None] = mapped_column(
        ForeignKey("cash_movements.id"), nullable=True
    )
    blockchain_transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("blockchain_transactions.id"), nullable=True
    )
    asset_code: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_linked: Mapped[Decimal] = mapped_column(ExactDecimal(64), nullable=False)
    valuation_status: Mapped[str] = mapped_column(String(16), nullable=False)
    eur_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 2), nullable=True)
    # Precio manual en USD por unidad, solo para cripto que no es stablecoin USD.
    usd_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    fx_rate_eur_usd: Mapped[Decimal | None] = mapped_column(Numeric(20, 10), nullable=True)
    fx_rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    fx_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    fx_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)

    link: Mapped[TransferLink] = relationship(back_populates="legs")
    bank_transaction: Mapped[BankTransaction | None] = relationship()
    cash_movement: Mapped[CashMovement | None] = relationship()
    blockchain_transaction: Mapped[BlockchainTransaction | None] = relationship()
