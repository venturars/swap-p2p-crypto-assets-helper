"""Servicios de operaciones, efectivo y resumen contable, con auditoría."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from crypto_manager.blockchain.networks import NETWORKS
from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.models import (
    Asset,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    Operation,
    SyncHistory,
    Wallet,
    WalletNetwork,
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


def network_name(chain_id: int) -> str:
    """Nombre de red de NETWORKS, o el chain_id si la red no está soportada."""
    return NETWORKS[chain_id].name if chain_id in NETWORKS else str(chain_id)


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
        rows = self.session.execute(select(CashMovement.direction, CashMovement.amount_eur)).all()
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
        month_end_utc = datetime(next_year, next_month, 1, tzinfo=tz).astimezone(UTC)
        operations_this_month = len(
            self.session.scalars(
                select(Operation.id).where(
                    Operation.occurred_at >= month_start_local.astimezone(UTC),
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
                select(BlockchainTransaction.id).where(BlockchainTransaction.operation_id.is_(None))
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

    def active_chain_ids(self) -> list[int]:
        """Redes distintas de las carteras activas, ordenadas por chain_id.

        Las redes salen de ``wallet_networks``; una cartera dada de baja no cuenta.
        No filtra por ``NETWORKS``: quien sincroniza o resume comprueba el catálogo.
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

    def sync_chain(self, chain_id: int) -> dict[str, Any]:
        """Sincroniza una red con su RPC configurado y devuelve el resultado saneado.

        Los errores de configuración (red no soportada, fecha ausente o posterior al último
        bloque) salen como ``DomainError`` de validación. Un fallo del RPC queda registrado
        en ``sync_history`` y se devuelve con ``status = failed``.
        """
        from crypto_manager.blockchain.networks import get_network
        from crypto_manager.blockchain.rpc import RpcClient
        from crypto_manager.blockchain.sync import sync_chain as run_sync
        from crypto_manager.config.logging import redact_text
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()
        try:
            network = get_network(chain_id)
            rpc_url = getattr(settings, network.rpc_env_var.lower())
            rpc = RpcClient(
                network=network,
                rpc_url=rpc_url,
                max_block_range=settings.max_block_range_for(chain_id),
            )
            result = run_sync(
                self.session,
                settings,
                rpc,
                chain_id,
                on_batch_committed=self.session.commit,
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

    def sync_wallet(self, wallet_id: int) -> list[dict[str, Any]]:
        """Sincroniza una cartera activa en cada una de sus redes y devuelve un resultado por red.

        Cada red lee solo los tokens que la cartera sigue en ella y tiene su propio punto de
        control. Lanza ``NotFoundError`` si la cartera no existe o está dada de baja. Un error
        de configuración de una red (red no soportada, RPC sin URL) deja esa red como
        ``failed`` con su resumen saneado y no detiene las demás. Un fallo del RPC queda en
        ``sync_history`` con ``status = failed``.
        """
        from crypto_manager.config.settings import get_settings

        wallet = self.session.get(Wallet, wallet_id)
        if wallet is None or not wallet.is_active:
            raise NotFoundError(f"Cartera {wallet_id} no encontrada", code="CARTERA_NO_ENCONTRADA")
        settings = self.settings or get_settings()
        outcomes: list[dict[str, Any]] = []
        for chain_id in sorted(network.chain_id for network in wallet.networks):
            try:
                outcomes.append(self._sync_wallet_network(wallet, chain_id, settings))
            except DomainError as exc:
                outcomes.append(
                    {
                        "wallet_id": wallet.id,
                        "chain_id": chain_id,
                        "network": network_name(chain_id),
                        "status": "failed",
                        "start_block": None,
                        "end_block": None,
                        "records_inserted": 0,
                        "records_skipped": 0,
                        "error_summary": exc.message,
                    }
                )
        return outcomes

    def _sync_wallet_network(self, wallet: Wallet, chain_id: int, settings: Any) -> dict[str, Any]:
        """Sincroniza una cartera en una red y devuelve su resultado saneado."""
        from crypto_manager.blockchain.networks import get_network
        from crypto_manager.blockchain.rpc import RpcClient
        from crypto_manager.blockchain.sync import sync_wallet as run_wallet_sync
        from crypto_manager.config.logging import redact_text

        try:
            network = get_network(chain_id)
        except ValueError as exc:
            raise DomainError(redact_text(str(exc)), code="SINCRONIZACION_NO_VALIDA") from exc
        rpc_url = getattr(settings, network.rpc_env_var.lower())
        if not rpc_url:
            raise DomainError("RPC no configurado para la red", code="SINCRONIZACION_NO_VALIDA")
        rpc = RpcClient(
            network=network,
            rpc_url=rpc_url,
            max_block_range=settings.max_block_range_for(chain_id),
        )
        try:
            result = run_wallet_sync(
                self.session,
                rpc,
                wallet,
                chain_id,
                on_batch_committed=self.session.commit,
            )
        except ValueError as exc:
            raise DomainError(redact_text(str(exc)), code="SINCRONIZACION_NO_VALIDA") from exc
        return {
            "wallet_id": wallet.id,
            "chain_id": chain_id,
            "network": network.name,
            "status": result.status,
            "start_block": result.start_block,
            "end_block": result.end_block,
            "records_inserted": result.records_inserted,
            "records_skipped": result.records_skipped,
            "error_summary": result.error_summary,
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
        from crypto_manager.blockchain.networks import NETWORKS
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()

        wallets = self.session.scalars(
            select(Wallet).where(Wallet.is_active.is_(True)).order_by(Wallet.id)
        ).all()
        wallet_rows = [
            {
                "label": wallet.alias,
                "network": network_name(network.chain_id),
                "chain_id": network.chain_id,
                "address": wallet.display_address,
            }
            for wallet in wallets
            for network in sorted(wallet.networks, key=lambda n: n.chain_id)
        ]
        wallet_rows.sort(key=lambda row: row["chain_id"])

        sync_rows: list[dict[str, Any]] = []
        for chain_id in self.active_chain_ids():
            if chain_id not in NETWORKS:
                continue
            name = network_name(chain_id)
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
                "network": network_name(chain_id),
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
                "network": network_name(tx.chain_id),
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
                    network_name(network.chain_id)
                    for network in sorted(wallet.networks, key=lambda n: n.chain_id)
                ],
                "display_address": wallet.display_address,
            }
            for wallet in wallets
        ]

    def wallet_report(self, wallet_id: int) -> dict[str, Any]:
        """Informe de una cartera propia: saldos, estadísticas, contrapartes y sincronización.

        Saldo por activo = entradas menos salidas, con filas confirmadas y no revertidas.
        Un envío entre carteras propias es una sola fila ``outgoing`` de origen: resta en el
        origen y abona en el destino, porque ese destino se identifica por ``to_address``.
        Lanza ``NotFoundError`` si la cartera no existe o no es propia. No llama al RPC.
        """
        from crypto_manager.config.settings import get_settings

        settings = self.settings or get_settings()
        wallet = self.session.get(Wallet, wallet_id)
        if wallet is None or not wallet.is_active:
            raise NotFoundError(f"Cartera {wallet_id} no encontrada")
        address = wallet.address.lower()
        wallet_chains = {network.chain_id for network in wallet.networks}

        # Solo las carteras activas son propias para clasificar: una dada de baja es contraparte
        # externa. Por red, qué direcciones activas están presentes.
        own_all = {
            addr.lower()
            for addr in self.session.scalars(
                select(Wallet.address).where(Wallet.is_active.is_(True))
            ).all()
        }
        own_by_chain: dict[int, set[str]] = {}
        for chain_id, addr in self.session.execute(
            select(WalletNetwork.chain_id, Wallet.address)
            .join(Wallet, WalletNetwork.wallet_id == Wallet.id)
            .where(Wallet.is_active.is_(True))
        ).all():
            own_by_chain.setdefault(chain_id, set()).add(addr.lower())

        # Movimientos de la cartera: sus propias filas más las salidas de otras carteras propias
        # de la misma red que apuntan a su dirección. Cada fila aparece una sola vez.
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

        per_asset: dict[str, dict[str, Any]] = {}
        times: list[datetime] = []
        unlinked = 0
        for tx, code in rows:
            item = per_asset.setdefault(code, _asset_bucket())
            own_row = tx.wallet_id == wallet.id
            outgoing = tx.direction == "outgoing"
            to_addr = tx.to_address.lower() if tx.to_address else None
            amount = Decimal(tx.amount)
            times.append(tx.block_timestamp)
            item["movimientos"] += 1
            if tx.operation_id is None:
                unlinked += 1

            # Una salida hacia la propia dirección es entrada y salida a la vez (autotransfer).
            if not outgoing or to_addr == address:
                item["entradas"] += amount
            if outgoing and own_row:
                item["salidas"] += amount

            if outgoing and to_addr in own_by_chain.get(tx.chain_id, set()):
                item["internal_amount"] += amount
                if own_row:
                    item["sent"] += 1
                else:
                    item["received"] += 1

            # Contraparte externa: solo filas propias; las direcciones de carteras propias se excluyen.
            if own_row:
                counterparty = tx.to_address if outgoing else tx.from_address
                if counterparty and counterparty.lower() not in own_all:
                    key = counterparty.lower()
                    slot = item["cp"].setdefault(key, [Decimal(0), 0])
                    slot[0] += amount
                    slot[1] += 1

            direction = "outgoing" if own_row and outgoing else "incoming"
            key_largest = (amount, tx.id)
            if item["largest_key"] is None or key_largest > item["largest_key"]:
                item["largest_key"] = key_largest
                item["largest"] = {
                    "asset": code,
                    "direction": direction,
                    "amount": amount,
                    "occurred_at": settings.display_dt(tx.block_timestamp),
                    "counterparty": (tx.to_address if direction == "outgoing" else tx.from_address),
                    "tx_hash": tx.tx_hash,
                }

        balances: list[dict[str, Any]] = []
        counterparties: list[dict[str, Any]] = []
        largest_movements: list[dict[str, Any]] = []
        internal_transfers: list[dict[str, Any]] = []
        for code in sorted(per_asset):
            item = per_asset[code]
            balances.append(
                {
                    "asset": code,
                    "entradas": item["entradas"],
                    "salidas": item["salidas"],
                    "saldo": item["entradas"] - item["salidas"],
                    "movimientos": item["movimientos"],
                }
            )
            pairs = [(addr, amt, n) for addr, (amt, n) in item["cp"].items()]
            counterparties.append(
                {
                    "asset": code,
                    "by_amount": [
                        {"address": addr, "amount": amt, "count": n}
                        for addr, amt, n in sorted(pairs, key=lambda p: (-p[1], p[0]))[:5]
                    ],
                    "by_count": [
                        {"address": addr, "count": n, "amount": amt}
                        for addr, amt, n in sorted(pairs, key=lambda p: (-p[2], p[0]))[:5]
                    ],
                }
            )
            largest_movements.append(item["largest"])
            internal_transfers.append(
                {
                    "asset": code,
                    "count": item["sent"] + item["received"],
                    "amount": item["internal_amount"],
                    "sent": item["sent"],
                    "received": item["received"],
                }
            )

        last_syncs = []
        for network in sorted(wallet.networks, key=lambda n: n.chain_id):
            name = network_name(network.chain_id)
            last = self._last_sync_row(name)
            last_syncs.append(
                {
                    "network": name,
                    "status": last.status if last is not None else "not_run",
                    "finished_at": (
                        settings.display_dt(last.finished_at)
                        if last is not None and last.finished_at is not None
                        else None
                    ),
                    "error_summary": last.error_summary if last is not None else None,
                }
            )
        return {
            "wallet": {
                "id": wallet.id,
                "alias": wallet.alias,
                "networks": [
                    network_name(network.chain_id)
                    for network in sorted(wallet.networks, key=lambda n: n.chain_id)
                ],
                "display_address": wallet.display_address,
            },
            "has_movements": bool(rows),
            "balances": balances,
            "activity": {
                "first": settings.display_dt(min(times)) if times else None,
                "last": settings.display_dt(max(times)) if times else None,
            },
            "counterparties": counterparties,
            "largest_movements": largest_movements,
            "internal_transfers": internal_transfers,
            "unlinked_count": unlinked,
            "last_syncs": last_syncs,
        }


def _asset_bucket() -> dict[str, Any]:
    """Acumuladores por activo del informe de cartera."""
    return {
        "entradas": Decimal(0),
        "salidas": Decimal(0),
        "movimientos": 0,
        "cp": {},
        "largest_key": None,
        "largest": None,
        "sent": 0,
        "received": 0,
        "internal_amount": Decimal(0),
    }
