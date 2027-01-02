"""Servicios de operaciones, efectivo y resumen contable, con auditoría."""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, selectinload

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.models import (
    Asset,
    AuditLog,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    CatalogToken,
    ImportBatch,
    Operation,
    SyncHistory,
    Wallet,
    WalletNetwork,
)
from crypto_manager.models.types import as_utc
from crypto_manager.operations.errors import DomainError, ExternalError, NotFoundError
from crypto_manager.operations.schemas import (
    BankTransactionFilter,
    CashMovementCreate,
    CashMovementFilter,
    CashMovementUpdate,
    OperationCreate,
    OperationUpdate,
    WalletTransactionFilter,
)
from crypto_manager.repositories import catalog
from crypto_manager.repositories.audit import record_audit
from crypto_manager.repositories.base import escape_like
from crypto_manager.repositories.retention import active_filter, is_blocked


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


_TX_HASH_PATTERN = re.compile(r"0x[0-9a-fA-F]{64}")


def network_name(session: Session, chain_id: int) -> str:
    """Nombre de la red en el catálogo, incluidas las dadas de baja; el chain_id si no existe."""
    row = catalog.get_network(session, chain_id)
    return row.name if row is not None else str(chain_id)


def explorer_tx_url(session: Session, chain_id: int, tx_hash: str | None) -> str | None:
    """URL del explorador del catálogo para un hash, o None si no hay red o hash válido.

    Usa también las redes dadas de baja, para que el histórico conserve su enlace.
    """
    row = catalog.get_network(session, chain_id)
    if row is None or not tx_hash or not _TX_HASH_PATTERN.fullmatch(tx_hash):
        return None
    return f"{row.explorer_url.rstrip('/')}/tx/{tx_hash}"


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

    def update_operation(self, op_id: str, data: OperationUpdate, reason: str = "") -> Operation:
        op = _required(self.session, Operation, op_id)
        before = _snapshot(op)
        for field, value in data.model_dump(exclude_unset=True).items():
            setattr(op, field, value)
        self.session.flush()
        record_audit(self.session, "operation", op.id, "update", before, _snapshot(op), reason)
        return op

    def link_bank_transaction(self, op_id: str, tx_id: int, reason: str = "") -> BankTransaction:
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
        if is_blocked(self.session, "operations", op_id):
            return None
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

        stmt = select(Operation).where(
            active_filter(self.session, "operations", Operation.id),
        )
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
            select(CashMovement.direction, CashMovement.amount_eur).where(
                active_filter(self.session, "cash_movements", CashMovement.id)
            )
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

        stmt = select(CashMovement).where(
            active_filter(self.session, "cash_movements", CashMovement.id)
        )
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

    def list_rows(self, filters: CashMovementFilter | None = None) -> list[dict[str, Any]]:
        """Lista de movimientos de efectivo con filtros, sin exponer ORM.

        Los filtros se combinan (Y). Las fechas son días de ``DISPLAY_TZ``: ``date_from`` es el
        inicio de su día y ``date_to`` incluye todo su día. ``text`` busca sin distinguir
        mayúsculas en la referencia de contraparte y la descripción, con ``%``, ``_`` y ``\\``
        escapados. Orden: fecha descendente y, a igualdad, id descendente. Lanza
        ``DomainError`` ``FILTRO_NO_VALIDO`` si el rango de fechas está invertido, antes de
        consultar.
        """
        flt = filters or CashMovementFilter()
        if flt.date_from is not None and flt.date_to is not None and flt.date_from > flt.date_to:
            raise DomainError("El rango de fechas está invertido", code="FILTRO_NO_VALIDO")

        tz = ZoneInfo(DISPLAY_TZ)
        stmt = select(CashMovement).where(
            active_filter(self.session, "cash_movements", CashMovement.id)
        )
        if flt.direction is not None:
            stmt = stmt.where(CashMovement.direction == flt.direction)
        if flt.text is not None:
            pattern = f"%{escape_like(flt.text)}%"
            stmt = stmt.where(
                or_(
                    CashMovement.counterparty_reference.ilike(pattern, escape="\\"),
                    CashMovement.description.ilike(pattern, escape="\\"),
                )
            )
        if flt.date_from is not None:
            start = datetime(flt.date_from.year, flt.date_from.month, flt.date_from.day, tzinfo=tz)
            stmt = stmt.where(CashMovement.occurred_at >= as_utc(start))
        if flt.date_to is not None:
            next_day = flt.date_to + timedelta(days=1)
            end = datetime(next_day.year, next_day.month, next_day.day, tzinfo=tz)
            stmt = stmt.where(CashMovement.occurred_at < as_utc(end))
        stmt = stmt.order_by(CashMovement.occurred_at.desc(), CashMovement.id.desc())
        return [_cash_movement_dict(mov) for mov in self.session.scalars(stmt).all()]

    def get_movement(self, mov_id: int) -> dict[str, Any]:
        """Detalle de un movimiento de efectivo, con su fecha de alta.

        ``created_at`` es la fecha del asiento ``create`` de ``audit_log`` para el movimiento, o
        ``None`` si no existe. Lanza ``NotFoundError`` si el movimiento no existe.
        """
        movement = self.session.get(CashMovement, mov_id)
        if movement is None or is_blocked(self.session, "cash_movements", mov_id):
            raise NotFoundError(f"Movimiento de efectivo {mov_id} no encontrado")
        created = self.session.scalar(
            select(AuditLog.created_at)
            .where(
                AuditLog.entity_type == "cash_movement",
                AuditLog.entity_id == str(mov_id),
                AuditLog.action == "create",
                AuditLog.blocked_until.is_(None),
            )
            .order_by(AuditLog.id.asc())
            .limit(1)
        )
        detail = _cash_movement_dict(movement)
        detail["created_at"] = as_utc(created) if created is not None else None
        return detail

    def summary(self, filters: CashMovementFilter | None = None) -> dict[str, Any]:
        """Totales en EUR de los mismos movimientos que ``list_rows``, en ``Decimal``.

        Devuelve entradas, salidas, neto y recuento. Hereda las validaciones de ``list_rows``.
        """
        return _summarize_rows(self.list_rows(filters))


class AccountingService:
    """Resumen contable por activo y red, con saldo bancario de la última lectura AIS."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def list_assets(self) -> list[Asset]:
        """Devuelve los activos económicos registrados, ordenados por código."""
        return list(self.session.scalars(select(Asset).order_by(Asset.code)))

    def _asset_balances(self) -> dict[str, dict[int, Decimal]]:
        """Calcula saldos confirmados por código de activo y chain_id en Decimal."""
        rows = self.session.execute(
            select(
                Asset.code,
                BlockchainTransaction.chain_id,
                BlockchainTransaction.direction,
                BlockchainTransaction.to_address,
                BlockchainTransaction.amount,
            )
            .join(BlockchainTransaction, BlockchainTransaction.asset_id == Asset.id)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(
                BlockchainTransaction.confirmation_status == "confirmed",
                BlockchainTransaction.reorged_at.is_(None),
                Wallet.is_active.is_(True),
            )
        ).all()
        # Solo las carteras activas cuentan como propias.
        own_wallets = {
            (chain_id, address)
            for chain_id, address in self.session.execute(
                select(WalletNetwork.chain_id, Wallet.address)
                .join(Wallet, WalletNetwork.wallet_id == Wallet.id)
                .where(Wallet.is_active.is_(True))
            ).all()
        }
        balances: dict[str, dict[int, Decimal]] = {}
        for code, chain_id, direction, to_address, amount in rows:
            # Un envío entre carteras propias no cambia el saldo agregado:
            # se guarda una sola fila outgoing y no se descuenta aquí.
            if (
                direction == "outgoing"
                and to_address is not None
                and (chain_id, to_address.lower()) in own_wallets
            ):
                continue
            by_chain = balances.setdefault(code, {})
            value = Decimal(amount)
            by_chain[chain_id] = by_chain.get(chain_id, Decimal(0)) + (
                value if direction == "incoming" else -value
            )
        return balances

    @staticmethod
    def _latest_bank_balance_eur(session: Session) -> Decimal:
        """Último saldo EUR informado por AIS o por un extracto, sin inventar cifras."""
        summaries = session.scalars(
            select(ImportBatch.summary_json)
            .where(ImportBatch.source_type == "bank", ImportBatch.summary_json.is_not(None))
            .order_by(ImportBatch.finished_at.desc(), ImportBatch.id.desc())
        ).all()
        for summary in summaries:
            if isinstance(summary, dict) and summary.get("eur_balance") is not None:
                try:
                    return Decimal(str(summary["eur_balance"]))
                except InvalidOperation:
                    continue
        return Decimal("0.00")

    def dashboard_summary(self) -> dict[str, Any]:
        """Devuelve saldos por activo, totales y contadores del mes en Europe/Madrid."""
        cash_balance = CashService(self.session).cash_balance()
        bank_balance = self._latest_bank_balance_eur(self.session)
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
        month_end_utc = datetime(next_year, next_month, 1, tzinfo=tz).astimezone(UTC)
        operations_this_month = len(
            self.session.scalars(
                select(Operation.id).where(
                    active_filter(self.session, "operations", Operation.id),
                    Operation.occurred_at >= month_start_local.astimezone(UTC),
                    Operation.occurred_at < month_end_utc,
                )
            ).all()
        )

        unmatched_bank = len(
            self.session.scalars(
                select(BankTransaction.id).where(
                    active_filter(self.session, "bank_transactions", BankTransaction.id),
                    BankTransaction.operation_id.is_(None),
                )
            ).all()
        )
        unmatched_chain = len(
            self.session.scalars(
                select(BlockchainTransaction.id).where(
                    active_filter(
                        self.session, "blockchain_transactions", BlockchainTransaction.id
                    ),
                    BlockchainTransaction.operation_id.is_(None),
                )
            ).all()
        )

        # Las ejecuciones de una cartera (target "wallet:<id>") no cambian el estado de la red.
        last_sync = self.session.scalar(
            select(SyncHistory.status)
            .where(
                or_(
                    SyncHistory.target.is_(None),
                    SyncHistory.target.not_like("wallet:%"),
                )
            )
            .order_by(SyncHistory.started_at.desc())
            .limit(1)
        )

        return {
            "eur_revolut_balance": bank_balance,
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

        self.session = session
        self.provider = EnableBankingProvider(settings, session)

    def last_sync_status(self, *, today: date | None = None) -> dict[str, Any]:
        """Fecha de la última sincronización AIS correcta, solo como aviso informativo."""
        from crypto_manager.operations.banking_sync_status import last_sync_status

        return last_sync_status(self.session, today=today)

    def status(self) -> dict[str, Any]:
        return self.provider.get_connection_status()

    def start_authorization(self) -> dict[str, Any]:
        return self.provider.start_authorization()

    def start_local_authorization(self) -> dict[str, Any]:
        """Inicia la autorización AIS con retorno local en loopback.

        Abre el servidor de retorno y solo después pide la URL SCA con el ``state`` de ese servidor. Devuelve ``url``, ``callback`` (objeto con
        ``wait_code`` y ``close``) y ``timeout_seconds``. Si el servidor no se abre, lanza
        ``DomainError`` ``RETORNO_LOCAL_NO_DISPONIBLE`` y no devuelve URL.
        """
        from uuid import uuid4

        from crypto_manager.banking.enable_banking import EnableBankingError
        from crypto_manager.banking.local_callback import start_local_callback
        from crypto_manager.config.logging import redact_text

        settings = self.provider.settings
        key_path = settings.enable_banking_private_key_path
        if key_path is None:
            raise DomainError(
                "Configure ENABLEBANKING_PRIVATE_KEY_PATH para el retorno local",
                code="RETORNO_LOCAL_NO_DISPONIBLE",
            )
        state = uuid4().hex
        timeout = settings.enable_banking_callback_timeout_seconds
        try:
            callback = start_local_callback(
                settings.enable_banking_redirect_url,
                cert_dir=key_path.parent,
                state=state,
                timeout_seconds=timeout,
            )
        except EnableBankingError as exc:
            raise DomainError(redact_text(str(exc)), code="RETORNO_LOCAL_NO_DISPONIBLE") from exc
        try:
            result = self.provider.start_authorization(
                redirect_url=callback.redirect_url, state=state
            )
        except Exception:
            callback.close()
            raise
        return {"url": result.get("url"), "callback": callback, "timeout_seconds": timeout}

    def complete_and_sync(self, code: str, *, strategy: str = "longest") -> dict[str, Any]:
        self.provider.complete_authorization(code)
        counters = self.provider.sync_transactions(strategy=strategy)
        return {"status": self.provider.get_connection_status(), "sync": counters}

    def sync_now(self, *, strategy: str = "longest") -> dict[str, Any]:
        """Sincroniza los movimientos con la sesión AIS ya autorizada, sin código SCA.

        Lanza ``DomainError`` ``SIN_SESION_AIS`` si no hay sesión. Devuelve el estado de la
        conexión y los contadores de la sincronización, sin datos de movimientos.
        """
        if not self.status()["has_session"]:
            raise DomainError(
                "No hay sesión AIS. Use «Iniciar autorización» antes de sincronizar.",
                code="SIN_SESION_AIS",
            )
        counters = self.provider.sync_transactions(strategy=strategy)
        return {"status": self.provider.get_connection_status(), "sync": counters}

    def disconnect(self) -> None:
        self.provider.disconnect()

    def list_transactions(
        self,
        filters: BankTransactionFilter | None = None,
        sort_by: Literal["date", "amount", "counterparty"] = "date",
        descending: bool = True,
    ) -> list[dict[str, Any]]:
        """Lista movimientos bancarios con filtros, orden y adjuntos, sin exponer ORM.

        Los filtros se combinan (Y); ``text`` busca en descripción, contraparte y
        referencia. ``amount`` compara el valor absoluto del importe. Lanza ``DomainError``
        ``FILTRO_NO_VALIDO`` si el rango de fechas está invertido o el orden no existe.
        """
        if sort_by not in {"date", "amount", "counterparty"}:
            raise DomainError("Orden no válido", code="FILTRO_NO_VALIDO")
        flt = filters or BankTransactionFilter()
        if flt.date_from is not None and flt.date_to is not None and flt.date_from > flt.date_to:
            raise DomainError("El rango de fechas está invertido", code="FILTRO_NO_VALIDO")

        stmt = (
            select(BankTransaction)
            .options(selectinload(BankTransaction.documents))
            .where(active_filter(self.session, "bank_transactions", BankTransaction.id))
        )
        if flt.direction is not None:
            stmt = stmt.where(BankTransaction.direction == flt.direction)
        if flt.status is not None:
            stmt = stmt.where(BankTransaction.status == flt.status)
        if flt.text is not None:
            pattern = f"%{escape_like(flt.text)}%"
            stmt = stmt.where(
                or_(
                    BankTransaction.description.ilike(pattern, escape="\\"),
                    BankTransaction.counterparty_name.ilike(pattern, escape="\\"),
                    BankTransaction.reference.ilike(pattern, escape="\\"),
                )
            )
        if flt.date_from is not None:
            stmt = stmt.where(BankTransaction.booking_date >= flt.date_from)
        if flt.date_to is not None:
            stmt = stmt.where(BankTransaction.booking_date <= flt.date_to)
        if flt.amount is not None:
            stmt = stmt.where(
                func.abs(BankTransaction.amount_eur) == abs(flt.amount).quantize(Decimal("0.01"))
            )

        columns = {
            "date": (BankTransaction.booking_date, BankTransaction.id),
            "amount": (BankTransaction.amount_eur, BankTransaction.id),
            "counterparty": (BankTransaction.counterparty_name, BankTransaction.id),
        }
        primary, tie_breaker = columns[sort_by]
        order = (
            (primary.desc(), tie_breaker.desc())
            if descending
            else (primary.asc(), tie_breaker.asc())
        )
        stmt = stmt.order_by(*order)
        return [_bank_transaction_dict(tx, self.session) for tx in self.session.scalars(stmt).all()]

    def summary(self, filters: BankTransactionFilter | None = None) -> dict[str, Any]:
        """Resumen agregado en EUR de los mismos movimientos que ``list_transactions``.

        Reutiliza la lista con los mismos filtros, así que hereda sus validaciones y lanza
        ``DomainError`` ``FILTRO_NO_VALIDO`` sin cifras parciales. Devuelve solo los totales
        de entradas, salidas, neto y recuento. Todos los importes son ``Decimal``.
        """
        return _summarize_rows(self.list_transactions(filters))

    def get_transaction(self, transaction_id: int) -> dict[str, Any]:
        """Detalle de un movimiento bancario con sus adjuntos, sin exponer ORM."""
        stmt = (
            select(BankTransaction)
            .options(selectinload(BankTransaction.documents))
            .where(BankTransaction.id == transaction_id)
        )
        tx = self.session.scalar(stmt)
        if tx is None or is_blocked(self.session, "bank_transactions", transaction_id):
            raise NotFoundError(f"Transacción bancaria {transaction_id} no encontrada")
        return _bank_transaction_dict(tx, self.session)


def _summarize_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Totales en ``Decimal`` de entradas, salidas, neto y recuento de movimientos.

    Cada importe cuenta por su valor absoluto según su dirección, así que el
    resultado no depende del signo guardado en la fila.
    """
    incoming = sum(
        (abs(r["amount_eur"]) for r in rows if r["direction"] == "incoming"),
        Decimal("0.00"),
    )
    outgoing = sum(
        (abs(r["amount_eur"]) for r in rows if r["direction"] == "outgoing"),
        Decimal("0.00"),
    )
    return {
        "incoming": incoming,
        "outgoing": outgoing,
        "net": incoming - outgoing,
        "count": len(rows),
    }


def _cash_movement_dict(mov: CashMovement) -> dict[str, Any]:
    """Serializa un movimiento de efectivo para la capa de UI, sin exponer ORM."""
    return {
        "id": mov.id,
        "occurred_at": as_utc(mov.occurred_at),
        "amount_eur": mov.amount_eur,
        "direction": mov.direction,
        "counterparty_reference": mov.counterparty_reference,
        "operation_id": mov.operation_id,
        "description": mov.description,
        "document_id": mov.document_id,
        "updated_at": as_utc(mov.updated_at),
    }


def _bank_transaction_dict(tx: BankTransaction, session: Session) -> dict[str, Any]:
    """Serializa un movimiento bancario y sus documentos para la capa de UI.

    Los documentos bloqueados por retención quedan fuera: la ficha no lee filas bloqueadas.
    """
    return {
        "id": tx.id,
        "account_id": tx.account_id,
        "booking_date": tx.booking_date,
        "value_date": tx.value_date,
        "description": tx.description,
        "counterparty_name": tx.counterparty_name,
        "counterparty_iban_masked": tx.counterparty_iban_masked,
        "reference": tx.reference,
        "amount_eur": tx.amount_eur,
        "currency": tx.currency,
        "status": tx.status,
        "direction": tx.direction,
        "classification": tx.classification,
        "operation_id": tx.operation_id,
        "fingerprint": tx.fingerprint,
        "is_duplicate": tx.is_duplicate,
        "imported_at": tx.imported_at,
        "documents": [
            {
                "id": doc.id,
                "original_filename": doc.original_filename,
                "file_type": doc.file_type,
                "file_size": doc.file_size,
                "category": doc.category,
                "description": doc.description,
                "uploaded_at": doc.uploaded_at,
            }
            for doc in sorted(tx.documents, key=lambda d: (d.uploaded_at, d.id), reverse=True)
            if not is_blocked(session, "documents", doc.id)
        ],
    }


def _wrapped_progress(
    progress: Callable[[dict[str, Any]], None], position: int, total: int
) -> Callable[[dict[str, Any]], None]:
    """Callback que añade a cada snapshot la posición de la red dentro del recorrido."""

    def envuelto(snapshot: dict[str, Any]) -> None:
        progress({**snapshot, "network_position": position, "networks_total": total})

    return envuelto


class WalletService:
    """Registro de carteras propias de solo lectura para la capa de UI."""

    def __init__(self, session: Session, settings: Any = None) -> None:
        self.session = session
        self.settings = settings

    def active_chain_ids(self) -> list[int]:
        """Redes distintas de las carteras activas, ordenadas por chain_id.

        Las redes salen de ``wallet_networks``; una cartera dada de baja no cuenta.
        No filtra por el catálogo: quien sincroniza o resume comprueba si la red está activa.
        """
        return list(
            self.session.scalars(
                select(WalletNetwork.chain_id)
                .join(Wallet, WalletNetwork.wallet_id == Wallet.id)
                .where(Wallet.is_active.is_(True))
                .distinct()
                .order_by(WalletNetwork.chain_id)
            ).all()
        )

    def sync_chain(
        self,
        chain_id: int,
        *,
        progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Sincroniza una red con su RPC configurado y devuelve el resultado saneado.

        Los errores de configuración (red no soportada, fecha ausente o posterior al último
        bloque) salen como ``DomainError`` de validación. Un fallo del RPC queda registrado
        en ``sync_history`` y se devuelve con ``status = failed``.

        ``progress`` y ``cancel_event`` (opcionales) se reenvían a la sincronización de red:
        el callback recibe un snapshot tras conocer el bloque objetivo y tras cada lote
        confirmado; el evento cancela entre lotes y cierra la fila como ``cancelled``.
        """
        from crypto_manager.blockchain.networks import network_config_from_row
        from crypto_manager.blockchain.rpc import RpcClient
        from crypto_manager.blockchain.sync import sync_chain as run_sync
        from crypto_manager.config.logging import redact_text
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()
        row = catalog.get_network(self.session, chain_id)
        if row is None:
            raise DomainError(
                f"Red no soportada: chain_id={chain_id}", code="SINCRONIZACION_NO_VALIDA"
            )
        if not row.activo:
            # Una red dada de baja se omite sin error ni entrada en sync_history (RF-10).
            return {
                "chain_id": chain_id,
                "network": row.name,
                "status": "omitted",
                "start_block": None,
                "end_block": None,
                "records_inserted": 0,
                "records_skipped": 0,
                "error_summary": None,
            }
        network = network_config_from_row(
            chain_id=row.chain_id,
            name=row.name,
            rpc_url=row.rpc_url,
            explorer_url=row.explorer_url,
            sync_start_date=row.sync_start_date,
        )
        try:
            rpc = RpcClient(
                network=network,
                rpc_url=network.rpc_url,
                max_block_range=settings.rpc_max_block_range,
            )
            result = run_sync(
                self.session,
                settings,
                rpc,
                network,
                on_batch_committed=self.session.commit,
                progress=progress,
                cancel_event=cancel_event,
            )
        except ValueError as exc:
            raise DomainError(redact_text(str(exc)), code="SINCRONIZACION_NO_VALIDA") from exc
        return {
            "chain_id": chain_id,
            "network": network.name,
            "status": result.status,
            "start_block": result.start_block,
            "end_block": result.end_block,
            "records_inserted": result.records_inserted,
            "records_skipped": result.records_skipped,
            "error_summary": result.error_summary,
        }

    def sync_wallet(
        self,
        wallet_id: int,
        chain_id: int | None = None,
        *,
        progress: Callable[[dict[str, Any]], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Sincroniza las redes de una cartera activa usando el punto de control de red.

        Sin ``chain_id`` sincroniza cada red de la cartera; con ``chain_id`` solo esa red, que
        debe pertenecer a la cartera (``DomainError`` ``RED_NO_VALIDA_PARA_CARTERA`` si no).
        Delega en ``sync_chain``: así el explorador y el registro comparten el mismo punto de
        control, no vuelven a recorrer la cadena desde el bloque 0 y leen todos los tokens
        seguidos de la red en una sola pasada. Lanza ``NotFoundError`` si la cartera no existe
        o está dada de baja. Un error de configuración de una red deja esa red como ``failed``
        con su resumen saneado y no detiene las demás.

        ``progress`` (opcional) recibe cada snapshot de red enriquecido con ``network_position``
        y ``networks_total``. ``cancel_event`` (opcional) es de cancelación cooperativa: si
        está activo al llegar a una red, esa red y las siguientes salen ``not_run`` sin llamar
        al RPC; una red devuelta ``cancelled`` por ``sync_chain`` pasa tal cual.
        """
        wallet = self._active_wallet(wallet_id)
        chains = sorted(network.chain_id for network in wallet.networks)
        if chain_id is not None:
            if chain_id not in chains:
                raise DomainError(
                    "La red no pertenece a la cartera", code="RED_NO_VALIDA_PARA_CARTERA"
                )
            chains = [chain_id]
        outcomes: list[dict[str, Any]] = []
        for posicion, red in enumerate(chains, start=1):
            if cancel_event is not None and cancel_event.is_set():
                # Interrupción pedida: ni esta red ni las siguientes se inician (RF-03).
                for pendiente in chains[posicion - 1 :]:
                    outcomes.append(
                        {
                            "wallet_id": wallet.id,
                            "chain_id": pendiente,
                            "network": network_name(self.session, pendiente),
                            "status": "not_run",
                            "start_block": None,
                            "end_block": None,
                            "records_inserted": 0,
                            "records_skipped": 0,
                            "error_summary": None,
                        }
                    )
                break
            chain_progress = (
                None if progress is None else _wrapped_progress(progress, posicion, len(chains))
            )
            try:
                outcome = self.sync_chain(red, progress=chain_progress, cancel_event=cancel_event)
            except DomainError as exc:
                outcome = {
                    "chain_id": red,
                    "network": network_name(self.session, red),
                    "status": "failed",
                    "start_block": None,
                    "end_block": None,
                    "records_inserted": 0,
                    "records_skipped": 0,
                    "error_summary": exc.message,
                }
            outcomes.append({"wallet_id": wallet.id, **outcome})
        return outcomes

    def reset_chain_sync(self, chain_id: int, *, start_date: date | None = None) -> dict[str, Any]:
        """Rebobina el punto de control de una red para volver a leer desde ``start_date``.

        Escribe una marca ``reset`` en ``sync_history`` que invalida el ``start_block`` y el
        ``last_completed_block`` anteriores; la siguiente sincronización resuelve el bloque
        inicial desde esa fecha y reanuda desde ahí sin borrar filas de ``blockchain_transactions``
        ni historial previo. Si no se indica ``start_date``, usa la fecha configurada en la red.
        """
        from crypto_manager.models.types import utcnow

        row = catalog.get_network(self.session, chain_id)
        if row is None:
            raise DomainError(
                f"Red no soportada: chain_id={chain_id}", code="SINCRONIZACION_NO_VALIDA"
            )
        fecha = start_date or row.sync_start_date
        if not isinstance(fecha, date):
            raise DomainError(
                "Fecha de inicio no configurada: indícala en la red o en reset_chain_sync",
                code="SINCRONIZACION_NO_VALIDA",
            )
        now = utcnow()
        self.session.add(
            SyncHistory(
                source_type="blockchain",
                provider="json-rpc",
                target=row.name,
                start_block=None,
                status="completed",
                checkpoint={"start_date": fecha.isoformat(), "reset": True},
                started_at=now,
                finished_at=now,
            )
        )
        self.session.flush()
        return {
            "chain_id": chain_id,
            "network": row.name,
            "status": "reset",
            "start_date": fecha.isoformat(),
        }

    def sync_all(self) -> list[dict[str, Any]]:
        """Sincroniza las redes de las carteras activas; un error de configuración no detiene
        las demás."""
        outcomes: list[dict[str, Any]] = []
        for chain_id in self.active_chain_ids():
            try:
                outcomes.append(self.sync_chain(chain_id))
            except DomainError as exc:
                outcomes.append(
                    {"chain_id": chain_id, "status": "failed", "error_summary": exc.message}
                )
        return outcomes

    def overview(self, limit: int = 200) -> dict[str, Any]:
        """Datos de la pestaña Wallets: carteras, estado de sincronización, saldos y movimientos.

        Las direcciones de contraparte solo salen a la aplicación local para mostrarlas; no se
        incluye ``raw_payload``.
        """
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()

        wallets = self.session.scalars(
            select(Wallet).where(Wallet.is_active.is_(True)).order_by(Wallet.id)
        ).all()
        wallet_rows = [
            {
                "label": wallet.alias,
                "network": network_name(self.session, network.chain_id),
                "chain_id": network.chain_id,
                "address": wallet.display_address,
            }
            for wallet in wallets
            for network in sorted(wallet.networks, key=lambda n: n.chain_id)
        ]
        wallet_rows.sort(key=lambda row: row["chain_id"])

        sync_rows: list[dict[str, Any]] = []
        for chain_id in self.active_chain_ids():
            if catalog.get_network(self.session, chain_id) is None:
                continue
            name = network_name(self.session, chain_id)
            last = self._last_sync_row(name)
            checkpoint = (
                last.checkpoint if last is not None and isinstance(last.checkpoint, dict) else {}
            )
            sync_rows.append(
                {
                    "network": name,
                    "chain_id": chain_id,
                    "status": last.status if last is not None else "not_run",
                    "start_block": last.start_block if last is not None else None,
                    "end_block": last.end_block if last is not None else None,
                    "start_date": checkpoint.get("start_date"),
                    "last_completed_block": checkpoint.get("last_completed_block"),
                    "records_inserted": last.records_inserted if last is not None else 0,
                    "records_skipped": last.records_skipped if last is not None else 0,
                    "finished_at": (
                        settings.display_dt(last.finished_at)
                        if last is not None and last.finished_at is not None
                        else None
                    ),
                    "error_summary": last.error_summary if last is not None else None,
                }
            )

        crypto_balances = AccountingService(self.session).dashboard_summary()["crypto_balances"]
        balance_rows = [
            {
                "asset": code,
                "chain_id": chain_id,
                "network": network_name(self.session, chain_id),
                "amount": amount,
            }
            for code, info in crypto_balances.items()
            for chain_id, amount in info["by_chain"].items()
        ]

        transactions = self.session.scalars(
            select(BlockchainTransaction)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(Wallet.is_active.is_(True))
            .order_by(BlockchainTransaction.block_timestamp.desc(), BlockchainTransaction.id.desc())
            .limit(limit)
        ).all()
        movement_rows = [
            {
                "date": settings.display_dt(tx.block_timestamp),
                "network": network_name(self.session, tx.chain_id),
                "wallet": tx.wallet.alias,
                "direction": tx.direction,
                "amount": tx.amount,
                "counterparty": tx.to_address if tx.direction == "outgoing" else tx.from_address,
                "tx_hash": tx.tx_hash,
            }
            for tx in transactions
        ]

        return {
            "wallets": wallet_rows,
            "sync": sync_rows,
            "balances": balance_rows,
            "movements": movement_rows,
        }

    def _last_sync_row(self, network: str) -> SyncHistory | None:
        """Última ejecución de sincronización de una red, por el nombre que guarda sync_history."""
        return self.session.scalars(
            select(SyncHistory)
            .where(SyncHistory.source_type == "blockchain", SyncHistory.target == network)
            .order_by(SyncHistory.id.desc())
            .limit(1)
        ).first()

    def own_wallets(self) -> list[dict[str, Any]]:
        """Carteras activas, ordenadas por id, con sus redes. Solo lee la base local."""
        wallets = self.session.scalars(
            select(Wallet).where(Wallet.is_active.is_(True)).order_by(Wallet.id)
        ).all()
        return [
            {
                "id": wallet.id,
                "alias": wallet.alias,
                "networks": [
                    network_name(self.session, network.chain_id)
                    for network in sorted(wallet.networks, key=lambda n: n.chain_id)
                ],
                "display_address": wallet.display_address,
            }
            for wallet in wallets
        ]

    def _active_wallet(self, wallet_id: int) -> Wallet:
        """Cartera activa o ``NotFoundError`` si no existe o está dada de baja."""
        wallet = self.session.get(Wallet, wallet_id)
        if wallet is None or not wallet.is_active:
            raise NotFoundError(f"Cartera {wallet_id} no encontrada", code="CARTERA_NO_ENCONTRADA")
        return wallet

    def _own_addresses_by_chain(self) -> dict[int, set[str]]:
        """Direcciones de carteras activas por red: son las contrapartes propias."""
        own_by_chain: dict[int, set[str]] = {}
        for chain_id, addr in self.session.execute(
            select(WalletNetwork.chain_id, Wallet.address)
            .join(Wallet, WalletNetwork.wallet_id == Wallet.id)
            .where(Wallet.is_active.is_(True))
        ).all():
            own_by_chain.setdefault(chain_id, set()).add(addr.lower())
        return own_by_chain

    def _movements(self, wallet: Wallet) -> list[dict[str, Any]]:
        """Movimientos confirmados y no revertidos de una cartera, vistos desde ella.

        Incluye sus filas propias y las salidas de otras carteras activas de la misma red que
        apuntan a su dirección. Una salida hacia la propia dirección cuenta como entrada y
        salida (autotransferencia); una salida entre carteras propias no se duplica. Las
        claves con prefijo ``_`` son internas y no salen a la interfaz.
        """
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()
        address = wallet.address.lower()
        wallet_chains = {network.chain_id for network in wallet.networks}
        own_by_chain = self._own_addresses_by_chain()
        rows = self.session.execute(
            select(BlockchainTransaction, Asset.code)
            .join(Asset, BlockchainTransaction.asset_id == Asset.id)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(
                BlockchainTransaction.confirmation_status == "confirmed",
                BlockchainTransaction.reorged_at.is_(None),
                Wallet.is_active.is_(True),
                or_(
                    BlockchainTransaction.wallet_id == wallet.id,
                    and_(
                        BlockchainTransaction.chain_id.in_(wallet_chains),
                        BlockchainTransaction.direction == "outgoing",
                        func.lower(BlockchainTransaction.to_address) == address,
                    ),
                ),
            )
            .order_by(BlockchainTransaction.id)
        ).all()

        movements: list[dict[str, Any]] = []
        for tx, code in rows:
            own_row = tx.wallet_id == wallet.id
            outgoing = tx.direction == "outgoing"
            to_addr = tx.to_address.lower() if tx.to_address else None
            amount = Decimal(tx.amount)
            enviada = own_row and outgoing
            counterparty = tx.to_address if enviada else tx.from_address
            kind = (
                "interna"
                if counterparty and counterparty.lower() in own_by_chain.get(tx.chain_id, set())
                else "externa"
            )
            occurred_at = settings.display_dt(tx.block_timestamp)
            movements.append(
                {
                    "id": tx.id,
                    "direction": "enviada" if enviada else "recibida",
                    "kind": kind,
                    "chain_id": tx.chain_id,
                    "network": network_name(self.session, tx.chain_id),
                    "asset": code,
                    "amount": amount,
                    "occurred_at": occurred_at,
                    "tx_hash": tx.tx_hash,
                    "explorer_tx_url": explorer_tx_url(self.session, tx.chain_id, tx.tx_hash),
                    "from_address": tx.from_address,
                    "to_address": tx.to_address,
                    "_ts": as_utc(tx.block_timestamp),
                    "_local_date": occurred_at.date(),
                    "_entrada": (not outgoing) or to_addr == address,
                    "_salida": enviada,
                }
            )
        return movements

    def wallet_summary(self, wallet_id: int) -> dict[str, Any]:
        """Cabecera de una cartera: saldos por red y moneda, valor en EUR, actividad y sincronización.

        Saldo = entradas menos salidas, con filas confirmadas y no revertidas. El valor en EUR
        se calcula solo en los saldos de stablecoins USD del catálogo, usando el tipo EUR/USD
        de la fuente configurada (``FX_RATE_SOURCE``, ``FX_RATE_PROVIDER``, ``FX_API_BASE_URL``
        y caché ``exchange_rates``); sin tipo disponible, los valores quedan en ``None``.
        Lanza ``NotFoundError`` si la cartera no existe o está dada de baja. No llama al RPC.
        """
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()
        wallet = self._active_wallet(wallet_id)
        movements = self._movements(wallet)

        fx_rate = self._eur_rate_info(settings)
        codigos_usd = {
            code
            for code, symbol in self.session.execute(
                select(CatalogToken.asset_code, CatalogToken.symbol)
            ).all()
            if symbol.strip().upper() in settings.stablecoin_symbols()
        }
        chains = sorted({n.chain_id for n in wallet.networks} | {m["chain_id"] for m in movements})
        by_network: list[dict[str, Any]] = []
        for chain_id in chains:
            acc: dict[str, dict[str, Decimal]] = {}
            for m in movements:
                if m["chain_id"] != chain_id:
                    continue
                item = acc.setdefault(m["asset"], {"entradas": Decimal(0), "salidas": Decimal(0)})
                if m["_entrada"]:
                    item["entradas"] += m["amount"]
                if m["_salida"]:
                    item["salidas"] += m["amount"]
            assets = [
                {
                    "asset": code,
                    "entradas": item["entradas"],
                    "salidas": item["salidas"],
                    "saldo": item["entradas"] - item["salidas"],
                    "eur_value": _eur_value(
                        code, item["entradas"] - item["salidas"], codigos_usd, fx_rate
                    ),
                }
                for code, item in sorted(acc.items())
            ]
            by_network.append(
                {
                    "chain_id": chain_id,
                    "network": network_name(self.session, chain_id),
                    "assets": assets,
                    "eur_total": _eur_total(assets),
                }
            )

        last_syncs = []
        for network in sorted(wallet.networks, key=lambda n: n.chain_id):
            last = self._last_sync_row(network_name(self.session, network.chain_id))
            last_syncs.append(
                {
                    "network": network_name(self.session, network.chain_id),
                    "chain_id": network.chain_id,
                    "status": last.status if last is not None else "not_run",
                    "end_block": last.end_block if last is not None else None,
                    "finished_at": (
                        settings.display_dt(last.finished_at)
                        if last is not None and last.finished_at is not None
                        else None
                    ),
                    "error_summary": last.error_summary if last is not None else None,
                }
            )

        stamps = [m["_ts"] for m in movements]
        return {
            "wallet": {
                "id": wallet.id,
                "alias": wallet.alias,
                "networks": [
                    network_name(self.session, network.chain_id)
                    for network in sorted(wallet.networks, key=lambda n: n.chain_id)
                ],
                "display_address": wallet.display_address,
            },
            "has_movements": bool(movements),
            "transaction_count": len(movements),
            "eur_total": _eur_total(
                [asset for network in by_network for asset in network["assets"]]
            ),
            "eur_rate": fx_rate,
            "activity": {
                "first": settings.display_dt(min(stamps)) if stamps else None,
                "last": settings.display_dt(max(stamps)) if stamps else None,
            },
            "by_network": by_network,
            "last_syncs": last_syncs,
        }

    def wallet_transactions(
        self,
        wallet_id: int,
        filters: WalletTransactionFilter | None = None,
        sort_by: Literal["asset", "network", "time"] = "time",
        descending: bool = True,
    ) -> list[dict[str, Any]]:
        """Lista de transacciones de una cartera, con filtros y orden.

        Los filtros se combinan (Y). ``date_from`` y ``date_to`` son inclusivos en la zona de
        visualización; ``counterparty`` busca en origen o destino sin distinguir mayúsculas.
        Lanza ``DomainError`` ``FILTRO_NO_VALIDO`` si el rango de fechas está invertido y
        ``FILTRO_INCOMPATIBLE`` si la moneda elegida pertenece a otra red.
        """
        if sort_by not in {"asset", "network", "time"}:
            raise DomainError("Orden no válido", code="FILTRO_NO_VALIDO")
        wallet = self._active_wallet(wallet_id)
        flt = filters or WalletTransactionFilter()
        if flt.date_from is not None and flt.date_to is not None and flt.date_from > flt.date_to:
            raise DomainError("El rango de fechas está invertido", code="FILTRO_NO_VALIDO")
        if flt.asset is not None and flt.chain_id is not None:
            chains = set(
                self.session.scalars(
                    select(CatalogToken.chain_id).where(
                        func.upper(CatalogToken.asset_code) == flt.asset.upper()
                    )
                ).all()
            )
            if chains and flt.chain_id not in chains:
                raise DomainError(
                    "La moneda seleccionada no pertenece a la red seleccionada",
                    code="FILTRO_INCOMPATIBLE",
                )

        selected = [m for m in self._movements(wallet) if _matches(m, flt)]
        ordered = _ordenar(selected, sort_by, descending)
        return [{k: v for k, v in m.items() if not k.startswith("_")} for m in ordered]

    def wallet_volume(
        self,
        wallet_id: int,
        period: Literal["day", "week", "month", "year"] = "month",
    ) -> list[dict[str, Any]]:
        """Entradas, salidas y neto por moneda y periodo (día, semana ISO, mes o año).

        Reglas de entradas y salidas iguales a ``wallet_summary``. Sin valoración ni ganancia.
        """
        if period not in {"day", "week", "month", "year"}:
            raise DomainError("Periodo no válido", code="FILTRO_NO_VALIDO")
        wallet = self._active_wallet(wallet_id)
        acc: dict[tuple[date, str], dict[str, Decimal]] = {}
        for m in self._movements(wallet):
            key = (_period_start(m["_local_date"], period), m["asset"])
            item = acc.setdefault(key, {"entradas": Decimal(0), "salidas": Decimal(0)})
            if m["_entrada"]:
                item["entradas"] += m["amount"]
            if m["_salida"]:
                item["salidas"] += m["amount"]
        # Periodos más nuevos primero; dentro de cada periodo, monedas en orden alfabético.
        ordenados = sorted(sorted(acc.items()), key=lambda entry: entry[0][0], reverse=True)
        return [
            {
                "period_start": start,
                "asset": asset,
                "entradas": item["entradas"],
                "salidas": item["salidas"],
                "neto": item["entradas"] - item["salidas"],
            }
            for (start, asset), item in ordenados
        ]

    def _eur_rate_info(self, settings: Any) -> dict[str, Any] | None:
        """Tipo EUR/USD de la fuente configurada, o None si no hay red ni caché."""
        try:
            return FrankfurterFxClient(settings, self.session).get_rate(base="EUR", quote="USD")
        except ExternalError:
            return None


_EUR_QUANT = Decimal("0.01")


def _eur_value(
    asset: str,
    amount: Decimal,
    codigos_usd: set[str],
    fx_rate: dict[str, Any] | None,
) -> Decimal | None:
    """Valor en EUR de un saldo de stablecoin USD con el tipo EUR/USD configurado."""
    if fx_rate is None or asset not in codigos_usd:
        return None
    rate = fx_rate["rate"]
    if rate is None or rate <= 0:
        return None
    return (amount / rate).quantize(_EUR_QUANT, rounding=ROUND_HALF_UP)


def _eur_total(assets: list[dict[str, Any]]) -> Decimal | None:
    """Suma de los valores EUR presentes; ``None`` si ninguna moneda tiene valor."""
    values = [a["eur_value"] for a in assets if a["eur_value"] is not None]
    return sum(values, Decimal(0)) if values else None


def _matches(m: dict[str, Any], flt: WalletTransactionFilter) -> bool:
    """Comprueba que un movimiento cumple todos los criterios informados."""
    if flt.asset is not None and m["asset"] != flt.asset.upper():
        return False
    if flt.chain_id is not None and m["chain_id"] != flt.chain_id:
        return False
    if flt.direction is not None and m["direction"] != flt.direction:
        return False
    if flt.amount is not None and m["amount"] != flt.amount:
        return False
    if flt.tx_hash is not None and (m["tx_hash"] or "").lower() != flt.tx_hash.lower():
        return False
    if flt.date_from is not None and m["_local_date"] < flt.date_from:
        return False
    if flt.date_to is not None and m["_local_date"] > flt.date_to:
        return False
    if flt.counterparty is not None:
        needle = flt.counterparty.lower()
        addresses = [(m["from_address"] or "").lower(), (m["to_address"] or "").lower()]
        if not any(needle in addr for addr in addresses if addr):
            return False
    return True


def _ordenar(items: list[dict[str, Any]], sort_by: str, descending: bool) -> list[dict[str, Any]]:
    """Ordena movimientos por fecha, moneda o red."""
    claves = {
        "asset": lambda m: m["asset"],
        "network": lambda m: m["network"],
        "time": lambda m: m["_ts"],
    }
    return sorted(items, key=lambda m: (claves[sort_by](m), m["id"]), reverse=descending)


def _period_start(day: date, period: str) -> date:
    """Primer día del periodo: el propio día, el lunes ISO, el día 1 del mes o el 1 de enero."""
    if period == "day":
        return day
    if period == "week":
        return day - timedelta(days=day.weekday())
    if period == "month":
        return day.replace(day=1)
    return date(day.year, 1, 1)
