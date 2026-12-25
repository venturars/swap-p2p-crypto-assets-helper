"""Servicios de operaciones, efectivo y resumen contable, con auditoría."""

from __future__ import annotations

from datetime import datetime, time, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.models import (
    Asset,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    Operation,
    SyncHistory,
    Wallet,
)
from crypto_manager.models.types import as_utc
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementUpdate,
    OperationCreate,
    OperationUpdate,
)
from crypto_manager.repositories.audit import record_audit


def _snapshot(entity: Any) -> dict[str, Any]:
    """Copia de las columnas ORM para before/after de auditoría."""
    return {
        attr.key: getattr(entity, attr.key)
        for attr in entity.__mapper__.column_attrs  # type: ignore[attr-defined]
    }


def _required(session: Session, model: type[Any], entity_id: Any) -> Any:
    entity = session.get(model, entity_id)
    if entity is None:
        raise NotFoundError(f"{model.__name__} {entity_id} no encontrado")
    return entity


class OperationService:
    """Alta, modificación y vinculación de operaciones sin borrado."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def create_operation(self, data: OperationCreate) -> Operation:
        op = Operation(id=str(uuid4()), **data.model_dump())
        self.session.add(op)
        self.session.flush()
        record_audit(
            self.session,
            "operation",
            op.id,
            "create",
            None,
            _snapshot(op),
            reason="Alta de operación",
        )
        return op

    def update_operation(
        self, op_id: str, data: OperationUpdate, reason: str = ""
    ) -> Operation:
        op = _required(self.session, Operation, op_id)
        before = _snapshot(op)
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(op, field, value)
        self.session.flush()
        record_audit(self.session, "operation", op.id, "update", before, _snapshot(op), reason)
        return op

    def link_bank_transaction(
        self, op_id: str, tx_id: int, reason: str = ""
    ) -> BankTransaction:
        _required(self.session, Operation, op_id)
        tx = _required(self.session, BankTransaction, tx_id)
        before = _snapshot(tx)
        tx.operation_id = op_id
        self.session.flush()
        record_audit(
            self.session, "bank_transaction", str(tx.id), "link", before, _snapshot(tx), reason
        )
        return tx

    def link_blockchain_transaction(
        self, op_id: str, tx_id: int, reason: str = ""
    ) -> BlockchainTransaction:
        _required(self.session, Operation, op_id)
        tx = _required(self.session, BlockchainTransaction, tx_id)
        before = _snapshot(tx)
        tx.operation_id = op_id
        self.session.flush()
        record_audit(
            self.session,
            "blockchain_transaction",
            str(tx.id),
            "link",
            before,
            _snapshot(tx),
            reason,
        )
        return tx

    def get_operation(self, op_id: str) -> Operation | None:
        return self.session.get(Operation, op_id)

    def list_operations(
        self,
        filters: dict[str, Any] | None = None,
        *,
        operation_type: str | None = None,
        status: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        text: str | None = None,
        limit: int = 200,
    ) -> list[Operation]:
        """Lista operaciones por tipo, estado, rango de fechas y texto libre."""
        params = filters or {}
        operation_type = operation_type or params.get("operation_type")
        status = status or params.get("status")
        date_from = date_from or params.get("date_from")
        date_to = date_to or params.get("date_to")
        text = text or params.get("text") or params.get("query")
        limit = params.get("limit", limit)

        stmt = select(Operation)
        if operation_type:
            stmt = stmt.where(Operation.operation_type == operation_type)
        if status:
            stmt = stmt.where(Operation.status == status)
        if date_from is not None:
            stmt = stmt.where(Operation.occurred_at >= as_utc(date_from))
        if date_to is not None:
            stmt = stmt.where(Operation.occurred_at <= as_utc(date_to))
        if text:
            pattern = f"%{text.strip()}%"
            stmt = stmt.where(
                or_(
                    Operation.description.ilike(pattern),
                    Operation.notes.ilike(pattern),
                    Operation.tax_notes.ilike(pattern),
                )
            )
        stmt = stmt.order_by(Operation.occurred_at.desc()).limit(limit)
        return list(self.session.scalars(stmt).all())


class CashService:
    """Gestión de movimientos de efectivo en EUR con Decimal."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def add_movement(self, data: CashMovementCreate) -> CashMovement:
        movement = CashMovement(**data.model_dump())
        self.session.add(movement)
        self.session.flush()
        record_audit(
            self.session,
            "cash_movement",
            str(movement.id),
            "create",
            None,
            _snapshot(movement),
            reason="Alta de movimiento de efectivo",
        )
        return movement

    def update_movement(
        self, mov_id: int, data: CashMovementUpdate, reason: str = ""
    ) -> CashMovement:
        movement = _required(self.session, CashMovement, mov_id)
        before = _snapshot(movement)
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(movement, field, value)
        self.session.flush()
        record_audit(
            self.session,
            "cash_movement",
            str(movement.id),
            "update",
            before,
            _snapshot(movement),
            reason,
        )
        return movement

    def cash_balance(self) -> Decimal:
        """Suma de entradas menos salidas, calculada en Decimal."""
        rows = self.session.execute(
            select(CashMovement.direction, CashMovement.amount_eur)
        ).all()
        total = Decimal("0.00")
        for direction, amount in rows:
            value = Decimal(amount)
            total += value if direction == "incoming" else -value
        return total

    def list_movements(
        self,
        filters: dict[str, Any] | None = None,
        *,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        direction: str | None = None,
        operation_id: str | None = None,
        limit: int = 200,
    ) -> list[CashMovement]:
        params = filters or {}
        date_from = date_from or params.get("date_from")
        date_to = date_to or params.get("date_to")
        direction = direction or params.get("direction")
        operation_id = operation_id or params.get("operation_id")
        limit = params.get("limit", limit)

        stmt = select(CashMovement)
        if date_from is not None:
            stmt = stmt.where(CashMovement.occurred_at >= as_utc(date_from))
        if date_to is not None:
            stmt = stmt.where(CashMovement.occurred_at <= as_utc(date_to))
        if direction:
            stmt = stmt.where(CashMovement.direction == direction)
        if operation_id:
            stmt = stmt.where(CashMovement.operation_id == operation_id)
        stmt = stmt.order_by(CashMovement.occurred_at.desc()).limit(limit)
        return list(self.session.scalars(stmt).all())


class AccountingService:
    """Resumen contable del tablero por activo y red; Fase 1 sin saldo bancario importado."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_assets(self) -> list[Asset]:
        """Devuelve los activos económicos registrados, ordenados por código."""
        return list(self.session.scalars(select(Asset).order_by(Asset.code)))

    def _asset_balances(self) -> dict[str, dict[int, Decimal]]:
        """Calcula saldos confirmados por código de activo y chain_id en Decimal."""
        rows = self.session.execute(
            select(Asset.code, BlockchainTransaction.chain_id, BlockchainTransaction.direction, BlockchainTransaction.amount)
            .join(BlockchainTransaction, BlockchainTransaction.asset_id == Asset.id)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(
                BlockchainTransaction.confirmation_status == "confirmed",
                BlockchainTransaction.reorged_at.is_(None),
                Wallet.is_own_wallet.is_(True),
            )
        ).all()
        balances: dict[str, dict[int, Decimal]] = {}
        for code, chain_id, direction, amount in rows:
            by_chain = balances.setdefault(code, {})
            value = Decimal(amount)
            by_chain[chain_id] = by_chain.get(chain_id, Decimal(0)) + (
                value if direction == "incoming" else -value
            )
        return balances

    def dashboard_summary(self) -> dict[str, Any]:
        """Devuelve saldos por activo, totales y contadores del mes en Europe/Madrid."""
        cash_balance = CashService(self.session).cash_balance()
        by_asset = self._asset_balances()
        crypto_balances = {
            code: {
                "by_chain": dict(sorted(networks.items())),
                "total": sum(networks.values(), Decimal(0)),
            }
            for code, networks in sorted(by_asset.items())
        }

        tz = ZoneInfo(DISPLAY_TZ)
        now_local = datetime.now(tz)
        month_start_local = datetime(now_local.year, now_local.month, 1, tzinfo=tz)
        next_year = now_local.year + (now_local.month == 12)
        next_month = 1 if now_local.month == 12 else now_local.month + 1
        month_end_utc = datetime(next_year, next_month, 1, tzinfo=tz).astimezone(timezone.utc)
        operations_this_month = len(
            self.session.scalars(
                select(Operation.id).where(
                    Operation.occurred_at >= month_start_local.astimezone(timezone.utc),
                    Operation.occurred_at < month_end_utc,
                )
            ).all()
        )

        unmatched_bank = len(
            self.session.scalars(
                select(BankTransaction.id).where(BankTransaction.operation_id.is_(None))
            ).all()
        )
        unmatched_chain = len(
            self.session.scalars(
                select(BlockchainTransaction.id).where(
                    BlockchainTransaction.operation_id.is_(None)
                )
            ).all()
        )

        last_sync = self.session.scalar(
            select(SyncHistory.status).order_by(SyncHistory.started_at.desc()).limit(1)
        )

        return {
            "eur_revolut_balance": Decimal("0.00"),
            "eur_cash_balance": cash_balance,
            "crypto_balances": crypto_balances,
            "operations_this_month": operations_this_month,
            "unmatched_movements": {
                "bank_transactions": unmatched_bank,
                "blockchain_transactions": unmatched_chain,
            },
            "last_sync_status": last_sync or "not_run",
        }


class BankSyncService:
    """Fachada de lectura bancaria AIS de solo lectura para la capa de UI."""

    def __init__(self, session: Session, settings: Any) -> None:
        from crypto_manager.banking.enable_banking import EnableBankingProvider

        self.provider = EnableBankingProvider(settings, session)

    def status(self) -> dict[str, Any]:
        return self.provider.get_connection_status()

    def start_authorization(self) -> dict[str, Any]:
        return self.provider.start_authorization()

    def complete_and_sync(self, code: str, *, strategy: str = "longest") -> dict[str, Any]:
        self.provider.complete_authorization(code)
        counters = self.provider.sync_transactions(strategy=strategy)
        return {"status": self.provider.get_connection_status(), "sync": counters}

    def disconnect(self) -> None:
        self.provider.disconnect()


class WalletService:
    """Registro de carteras propias de solo lectura para la capa de UI."""

    def __init__(self, session: Session, settings: Any = None) -> None:
        self.session = session
        self.settings = settings

    def register_default_wallets(self) -> int:
        from crypto_manager.blockchain.wallets import seed_default_wallets

        return len(seed_default_wallets(self.session, self.settings))
