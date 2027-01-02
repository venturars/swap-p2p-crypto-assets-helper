"""Bloqueo y purga RGPD de tablas con datos personales, con auditoría y plazo prudencial.

El plazo de seis años (31 de diciembre del sexto año natural posterior al evento) es un criterio
prudencial del titular, no una obligación legal invocada. Un bloqueo oculta la fila de lecturas y
exportaciones sin borrarla; la purga es siempre una llamada explícita y confirmada.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from crypto_manager.config import get_settings
from crypto_manager.models import (
    AuditLog,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    Counterparty,
    Document,
    ImportBatch,
    Operation,
    Payment,
    RetentionBlock,
    SyncHistory,
    TransferLink,
    TransferLinkLeg,
    Wallet,
)
from crypto_manager.models.types import as_utc, utcnow
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.transfer_links import desactivar_enlaces_por_purga
from crypto_manager.operations.wallets import WalletRegistryService, block_until
from crypto_manager.repositories.audit import record_audit
from crypto_manager.repositories.retention import is_blocked

PERSONAL_ENTITIES: frozenset[str] = frozenset(
    {
        "wallets",
        "cash_movements",
        "transfer_links",
        "bank_transactions",
        "documents",
        "operations",
        "counterparties",
        "payments",
        "import_batches",
        "sync_history",
        "audit_log",
    }
)

_PURGE_ORDER: tuple[str, ...] = (
    "payments",
    "documents",
    "cash_movements",
    "transfer_links",
    "bank_transactions",
    "operations",
    "counterparties",
    "import_batches",
    "sync_history",
)

_AUDIT_ENTITY: dict[str, str] = {
    "wallets": "wallet",
    "cash_movements": "cash_movement",
    "transfer_links": "transfer_link",
    "bank_transactions": "bank_transaction",
    "documents": "document",
    "operations": "operation",
    "counterparties": "counterparty",
    "payments": "payment",
    "import_batches": "import_batch",
    "sync_history": "sync_history",
    "audit_log": "audit_log",
}

_MODEL: dict[str, Any] = {
    "payments": Payment,
    "documents": Document,
    "cash_movements": CashMovement,
    "transfer_links": TransferLink,
    "bank_transactions": BankTransaction,
    "operations": Operation,
    "counterparties": Counterparty,
    "import_batches": ImportBatch,
    "sync_history": SyncHistory,
}

# Tablas cuyo bloqueo vive en su propia columna ``blocked_until``, no en ``retention_blocks``.
_OWN_BLOCKED_MODEL: dict[str, Any] = {"wallets": Wallet, "audit_log": AuditLog}


def _as_utc_moment(value: datetime | date) -> datetime:
    if isinstance(value, date) and not isinstance(value, datetime):
        return datetime(value.year, value.month, value.day, tzinfo=as_utc(utcnow()).tzinfo)
    return as_utc(value)


def _int_ids(entity_ids: list[str]) -> list[int]:
    return [int(value) for value in entity_ids if value.isdigit()]


class RetentionService:
    """Bloquea filas por plazo prudencial y las purga solo con confirmación explícita."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def block_entity(
        self,
        entity_type: str,
        entity_id: str | int,
        *,
        until: datetime | None = None,
        reason: str = "Bloqueo RGPD por plazo prudencial",
    ) -> RetentionBlock | None:
        """Bloquea una fila de cualquier tabla personal: deja de leerse y exportarse.

        ``wallets`` y ``audit_log`` guardan la marca en su columna ``blocked_until`` propia y no
        crean fila en ``retention_blocks``; el resto de tablas se registra en esa tabla. El asiento
        ``block`` en ``audit_log`` se conserva en ambas rutas y no se duplica si la columna propia
        ya cubre la fecha pedida.
        """
        if entity_type not in PERSONAL_ENTITIES:
            raise DomainError("Tipo de entidad no sujeto a bloqueo", code="ENTIDAD_NO_BLOQUEABLE")
        until_utc = as_utc(until) if until is not None else None
        if entity_type in _OWN_BLOCKED_MODEL:
            skip_audit = self._block_own_column(entity_type, entity_id, until_utc)
            if skip_audit:
                return None
            record_audit(
                self.session,
                _AUDIT_ENTITY[entity_type],
                str(entity_id),
                "block",
                None,
                {"blocked": True, "blocked_until": until_utc},
                reason=reason,
            )
            self.session.flush()
            return None
        row = self.session.scalars(
            select(RetentionBlock).where(
                RetentionBlock.entity_type == entity_type,
                RetentionBlock.entity_id == str(entity_id),
            )
        ).first()
        if row is None:
            row = RetentionBlock(
                entity_type=entity_type, entity_id=str(entity_id), blocked_until=until_utc
            )
            self.session.add(row)
        else:
            row.blocked_until = until_utc
        row.reason = reason
        self.session.flush()
        record_audit(
            self.session,
            _AUDIT_ENTITY[entity_type],
            str(entity_id),
            "block",
            None,
            {"blocked": True, "blocked_until": until_utc},
            reason=reason,
        )
        self.session.flush()
        return row

    def _block_own_column(
        self, entity_type: str, entity_id: str | int, until: datetime | None
    ) -> bool:
        """Escribe ``blocked_until`` en la fila propia. Devuelve True si el bloqueo ya cubría la fecha."""
        raw = str(entity_id)
        row = self.session.get(_OWN_BLOCKED_MODEL[entity_type], int(raw)) if raw.isdigit() else None
        if row is None:
            return False
        covered = until is not None and row.blocked_until is not None and row.blocked_until >= until
        if not covered:
            if row.blocked_until is None or (until is not None and row.blocked_until < until):
                row.blocked_until = until
            self.session.flush()
        return covered

    def block_due(self, *, now: datetime | None = None) -> dict[str, int]:
        """Aplica el plazo de seis años a efectivo, enlaces y sus asientos de auditoría."""
        reference = as_utc(now) if now is not None else utcnow()
        counts = {"cash_movements": 0, "transfer_links": 0, "audit_rows": 0}

        for mov in self.session.scalars(select(CashMovement)).all():
            if is_blocked(self.session, "cash_movements", mov.id):
                continue
            until = block_until(mov.updated_at)
            if until > reference:
                continue
            self.block_entity("cash_movements", mov.id, until=until)
            counts["cash_movements"] += 1
            counts["audit_rows"] += self._block_audit_rows("cash_movement", str(mov.id), until)

        for link in self.session.scalars(select(TransferLink)).all():
            if is_blocked(self.session, "transfer_links", link.id):
                continue
            until = block_until(_as_utc_moment(link.link_date))
            if until > reference:
                continue
            self.block_entity("transfer_links", link.id, until=until)
            counts["transfer_links"] += 1
            counts["audit_rows"] += self._block_audit_rows("transfer_link", str(link.id), until)

        self.session.flush()
        return counts

    def _block_audit_rows(self, entity_type: str, entity_id: str, until: datetime) -> int:
        rows = self.session.scalars(
            select(AuditLog).where(
                AuditLog.entity_type == entity_type,
                AuditLog.entity_id == entity_id,
                AuditLog.blocked_until.is_(None),
            )
        ).all()
        for row in rows:
            row.blocked_until = until
        return len(rows)

    def purge_expired(
        self, *, now: datetime | None = None, confirm: bool = False
    ) -> dict[str, int]:
        """Destruye lo bloqueado y vencido: carteras, resto de tablas y auditoría vencida."""
        if confirm is not True:
            raise DomainError(
                "La purga requiere confirmación explícita", code="CONFIRMACION_REQUERIDA"
            )
        reference = as_utc(now) if now is not None else utcnow()
        counts = WalletRegistryService(self.session).purge_expired_blocks(now=reference)

        expired = self.session.scalars(
            select(RetentionBlock).where(
                RetentionBlock.blocked_until.is_not(None),
                RetentionBlock.blocked_until <= reference,
            )
        ).all()
        by_type: dict[str, list[str]] = {}
        for row in expired:
            by_type.setdefault(row.entity_type, []).append(row.entity_id)

        totals: dict[str, int] = {key: 0 for key in _PURGE_ORDER}
        for entity_type in _PURGE_ORDER:
            ids = by_type.get(entity_type, [])
            if ids:
                totals[entity_type] = self._purge_entity(entity_type, ids)

        audit_deleted = (
            self.session.execute(
                delete(AuditLog).where(
                    AuditLog.blocked_until.is_not(None), AuditLog.blocked_until <= reference
                )
            ).rowcount
            or 0
        )
        for entity_type, entity_ids in by_type.items():
            audit_name = _AUDIT_ENTITY.get(entity_type)
            if audit_name is None or entity_type in {"audit_log", "wallets"}:
                continue
            audit_deleted += (
                self.session.execute(
                    delete(AuditLog).where(
                        AuditLog.entity_type == audit_name, AuditLog.entity_id.in_(entity_ids)
                    )
                ).rowcount
                or 0
            )
        counts["audit_rows"] = int(audit_deleted)

        self.session.execute(
            delete(RetentionBlock).where(
                RetentionBlock.blocked_until.is_not(None),
                RetentionBlock.blocked_until <= reference,
            )
        )
        for entity_type, count in totals.items():
            if count:
                record_audit(
                    self.session,
                    "retention",
                    entity_type,
                    "purge",
                    None,
                    {"purged": count},
                    reason="Purga al vencer el bloqueo",
                )
        self.session.flush()
        counts.update({f"retention_{key}": value for key, value in totals.items() if value})
        return counts

    def _purge_entity(self, entity_type: str, entity_ids: list[str]) -> int:
        if entity_type == "payments":
            return self._delete(Payment, Payment.id, _int_ids(entity_ids))
        if entity_type == "documents":
            self.session.execute(
                update(CashMovement)
                .where(CashMovement.document_id.in_(entity_ids))
                .values(document_id=None)
            )
            for doc in self.session.scalars(
                select(Document).where(Document.id.in_(entity_ids))
            ).all():
                self._unlink_file(doc)
            return self._delete(Document, Document.id, entity_ids)
        if entity_type == "cash_movements":
            ids = _int_ids(entity_ids)
            if not ids:
                return 0
            legs = list(
                self.session.scalars(
                    select(TransferLinkLeg).where(TransferLinkLeg.cash_movement_id.in_(ids))
                ).all()
            )
            desactivar_enlaces_por_purga(
                self.session, legs, reason="Baja por purga RGPD de movimiento"
            )
            self.session.execute(
                delete(TransferLinkLeg).where(TransferLinkLeg.cash_movement_id.in_(ids))
            )
            self.session.execute(
                update(Payment)
                .where(Payment.cash_movement_id.in_(ids))
                .values(cash_movement_id=None)
            )
            return self._delete(CashMovement, CashMovement.id, ids)
        if entity_type == "transfer_links":
            ids = _int_ids(entity_ids)
            if not ids:
                return 0
            self.session.execute(delete(TransferLinkLeg).where(TransferLinkLeg.link_id.in_(ids)))
            return self._delete(TransferLink, TransferLink.id, ids)
        if entity_type == "bank_transactions":
            ids = _int_ids(entity_ids)
            if not ids:
                return 0
            legs = list(
                self.session.scalars(
                    select(TransferLinkLeg).where(TransferLinkLeg.bank_transaction_id.in_(ids))
                ).all()
            )
            desactivar_enlaces_por_purga(
                self.session, legs, reason="Baja por purga RGPD de movimiento"
            )
            self.session.execute(
                delete(TransferLinkLeg).where(TransferLinkLeg.bank_transaction_id.in_(ids))
            )
            self.session.execute(
                update(Payment)
                .where(Payment.bank_transaction_id.in_(ids))
                .values(bank_transaction_id=None)
            )
            # La ficha `documents` y su fichero en disco se conservan: solo se anula la referencia.
            # El borrado del fichero corresponde a la purga del documento mismo, con su baja confirmada.
            self.session.execute(
                update(Document)
                .where(Document.bank_transaction_id.in_(ids))
                .values(bank_transaction_id=None)
            )
            return self._delete(BankTransaction, BankTransaction.id, ids)
        if entity_type == "operations":
            self.session.execute(
                update(BankTransaction)
                .where(BankTransaction.operation_id.in_(entity_ids))
                .values(operation_id=None)
            )
            self.session.execute(
                update(CashMovement)
                .where(CashMovement.operation_id.in_(entity_ids))
                .values(operation_id=None)
            )
            self.session.execute(
                update(BlockchainTransaction)
                .where(BlockchainTransaction.operation_id.in_(entity_ids))
                .values(operation_id=None)
            )
            self.session.execute(
                update(Document)
                .where(Document.operation_id.in_(entity_ids))
                .values(operation_id=None)
            )
            self.session.execute(
                update(Payment)
                .where(Payment.operation_id.in_(entity_ids))
                .values(operation_id=None)
            )
            return self._delete(Operation, Operation.id, entity_ids)
        if entity_type == "counterparties":
            self.session.execute(
                update(Operation)
                .where(Operation.counterparty_id.in_(_int_ids(entity_ids)))
                .values(counterparty_id=None)
            )
        model = _MODEL.get(entity_type)
        if model is None:
            return 0
        return self._delete(
            model,
            model.id,
            _int_ids(entity_ids)
            if entity_type not in {"documents", "operations", "payments"}
            else entity_ids,
        )

    def _delete(self, model: Any, column: Any, values: list[Any]) -> int:
        if not values:
            return 0
        result = self.session.execute(delete(model).where(column.in_(values)))
        return int(result.rowcount or 0)

    def _unlink_file(self, doc: Document) -> None:
        root = get_settings().documents_dir.resolve()
        candidate = (root / str(doc.storage_path or "")).resolve()
        if candidate != root / doc.internal_filename or not candidate.is_relative_to(root):
            return
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            pass


__all__ = ["PERSONAL_ENTITIES", "RetentionService"]
