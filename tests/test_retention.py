"""Bloqueo RGPD de tablas con datos personales, purga confirmada y exportación auditada."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from crypto_manager.accounting.link_pnl import aggregate_profit
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    BankAccount,
    BankTransaction,
    CashMovement,
    Document,
    Operation,
    RetentionBlock,
    TransferLink,
    TransferLinkLeg,
    Wallet,
)
from crypto_manager.models.types import iso_utc
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.retention import RetentionService
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    LinkLegInput,
    OperationCreate,
    TransferLinkCreate,
    WalletCreate,
)
from crypto_manager.operations.schemas import WalletToken as WalletTokenInput
from crypto_manager.operations.service import BankSyncService, CashService
from crypto_manager.operations.transfer_links import (
    TransferLinkService,
    desactivar_enlaces_por_purga,
)
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.reports.exporter import export_cash_movements, export_operations
from crypto_manager.repositories.retention import is_blocked

PAST = datetime(2020, 3, 1, 10, 0, tzinfo=UTC)
BASE_CHAIN = 8453
CARTERA = "0x1111111111111111111111111111111111111111"
CONTRATO_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"


def _cash(session, *, when=PAST, direction="incoming") -> CashMovement:
    mov = CashService(session).add_movement(
        CashMovementCreate(
            occurred_at=when,
            amount_eur=Decimal("25.00"),
            direction=direction,
            counterparty_reference="Ana",
        )
    )
    # El plazo se cuenta desde el evento (alta o corrección), guardado en updated_at.
    session.execute(
        CashMovement.__table__.update()
        .where(CashMovement.id == mov.id)
        .values(updated_at=iso_utc(when))
    )
    session.expire(mov)
    return mov


def _banco(
    session,
    *,
    fingerprint: str,
    description: str = "Movimiento",
    direction: str = "outgoing",
) -> BankTransaction:
    cuenta = session.scalars(select(BankAccount)).first()
    if cuenta is None:
        cuenta = BankAccount(provider="revolut", name="Cuenta de prueba")
        session.add(cuenta)
        session.flush()
    tx = BankTransaction(
        account_id=cuenta.id,
        booking_date=date(2026, 6, 1),
        description=description,
        counterparty_name="Ana",
        reference=None,
        amount_eur=Decimal("500.00"),
        currency="EUR",
        status="completed",
        direction=direction,
        fingerprint=fingerprint,
    )
    session.add(tx)
    session.flush()
    return tx


def test_bloqueo_oculta_movimiento_y_exportacion_queda_auditada(
    services: SimpleNamespace, settings: Settings, session, tmp_path: Path
) -> None:
    mov = _cash(session)
    session.commit()
    RetentionService(session).block_entity("cash_movements", mov.id)
    session.commit()

    assert is_blocked(session, "cash_movements", mov.id)
    assert CashService(session).list_rows() == []
    assert CashService(session).cash_balance() == Decimal("0.00")
    with pytest.raises(NotFoundError):
        CashService(session).get_movement(mov.id)

    out = tmp_path / "efectivo.csv"
    export_cash_movements(session, out)
    assert "Ana" not in out.read_text(encoding="utf-8-sig")
    audites = session.scalars(select(AuditLog).where(AuditLog.action == "export")).all()
    assert len(audites) == 1
    assert audites[0].after_json == {"entity_type": "cash_movements", "rows": 0, "format": "csv"}


def test_block_due_y_purga_confirmada_eliminan_lo_vencido(
    services: SimpleNamespace, session
) -> None:
    mov = _cash(session)
    session.commit()
    retention = RetentionService(session)

    assert retention.block_due() == {"cash_movements": 1, "transfer_links": 0, "audit_rows": 2}
    session.commit()
    assert is_blocked(session, "cash_movements", mov.id)

    with pytest.raises(DomainError, match="confirmación"):
        retention.purge_expired()
    with pytest.raises(DomainError):
        retention.block_entity("catalog_networks", 1)

    counts = retention.purge_expired(confirm=True)
    session.commit()
    assert counts["retention_cash_movements"] == 1
    assert session.get(CashMovement, mov.id) is None
    assert session.scalars(select(RetentionBlock)).all() == []
    assert session.scalars(select(AuditLog).where(AuditLog.action == "purge")).all()


def test_purga_no_toca_lo_que_aun_no_vence(services: SimpleNamespace, session) -> None:
    mov = _cash(session, when=datetime.now(UTC) - timedelta(days=1))
    session.commit()
    retention = RetentionService(session)
    assert retention.block_due() == {"cash_movements": 0, "transfer_links": 0, "audit_rows": 0}
    counts = retention.purge_expired(confirm=True)
    session.commit()
    assert counts.get("retention_cash_movements", 0) == 0
    assert session.get(CashMovement, mov.id) is not None


def test_purga_de_enlace_bloqueado_retira_sus_patas(services: SimpleNamespace, session) -> None:
    salida = _cash(session, direction="outgoing")
    entrada = _cash(session)
    session.commit()
    service = TransferLinkService(session)
    link = service.create_link(
        TransferLinkCreate(
            incoming=LinkLegInput(source_kind="cash", source_id=entrada.id),
            outgoing=LinkLegInput(source_kind="cash", source_id=salida.id),
        )
    )
    session.commit()

    RetentionService(session).block_entity("transfer_links", link["id"], until=PAST)
    session.commit()
    assert is_blocked(session, "transfer_links", link["id"])
    with pytest.raises(NotFoundError):
        service.get_link(link["id"])

    counts = RetentionService(session).purge_expired(confirm=True)
    session.commit()
    assert counts["retention_transfer_links"] == 1
    assert session.get(TransferLink, link["id"]) is None


# --- Escenario 9: la purga de un movimiento enlazado cierra el enlace ------------------------


def test_purga_de_efectivo_enlazado_cierra_el_enlace_y_agrega_sin_fallo(
    services: SimpleNamespace, session
) -> None:
    """RF-06: purgar efectivo enlazado da de baja el enlace con asiento y elimina todas sus patas."""
    salida = _cash(session, direction="outgoing")
    entrada = _cash(session)
    session.commit()
    service = TransferLinkService(session)
    enlace = service.create_link(
        TransferLinkCreate(
            incoming=LinkLegInput(source_kind="cash", source_id=entrada.id),
            outgoing=LinkLegInput(source_kind="cash", source_id=salida.id),
        )
    )
    session.commit()
    assert aggregate_profit(session, "month")["totals"]["links"] == 1

    RetentionService(session).block_entity("cash_movements", salida.id, until=PAST)
    session.commit()
    counts = RetentionService(session).purge_expired(confirm=True)
    session.commit()

    assert counts["retention_cash_movements"] == 1
    assert session.get(CashMovement, salida.id) is None
    link = session.get(TransferLink, enlace["id"])
    assert link is not None
    assert link.is_active is False
    assert link.deactivated_at is not None
    assert session.scalars(select(TransferLinkLeg)).all() == []
    (asiento,) = session.scalars(
        select(AuditLog).where(
            AuditLog.entity_type == "transfer_link", AuditLog.action == "deactivate"
        )
    ).all()
    assert asiento.entity_id == str(enlace["id"])
    assert asiento.reason == "Baja por purga RGPD de movimiento"
    resultado = aggregate_profit(session, "month")
    assert resultado["totals"]["links"] == 0

    # CB-05: purgar de nuevo no duplica el asiento ni falla con el enlace ya inactivo.
    RetentionService(session).purge_expired(confirm=True)
    session.commit()
    assert (
        len(
            session.scalars(
                select(AuditLog).where(
                    AuditLog.entity_type == "transfer_link", AuditLog.action == "deactivate"
                )
            ).all()
        )
        == 1
    )


def test_desactivar_enlaces_por_purga_no_duplica_y_ignora_listas_vacias(
    services: SimpleNamespace, session
) -> None:
    """CB-05: un enlace ya inactivo no duplica el asiento y la lista vacía no hace nada."""
    salida = _cash(session, direction="outgoing")
    entrada = _cash(session)
    session.commit()
    service = TransferLinkService(session)
    enlace = service.create_link(
        TransferLinkCreate(
            incoming=LinkLegInput(source_kind="cash", source_id=entrada.id),
            outgoing=LinkLegInput(source_kind="cash", source_id=salida.id),
        )
    )
    session.commit()
    service.deactivate_link(enlace["id"], confirm=True)
    session.commit()

    patas = list(
        session.scalars(
            select(TransferLinkLeg).where(
                TransferLinkLeg.cash_movement_id.in_([entrada.id, salida.id])
            )
        ).all()
    )
    assert len(patas) == 2
    assert desactivar_enlaces_por_purga(session, patas, reason="Baja por purga RGPD") == 2
    assert session.scalars(select(TransferLinkLeg)).all() == []
    assert desactivar_enlaces_por_purga(session, [], reason="Baja por purga RGPD") == 0
    # El único asiento «deactivate» es el de la baja manual: la ruta de purga no duplica.
    assert (
        len(
            session.scalars(
                select(AuditLog).where(
                    AuditLog.entity_type == "transfer_link", AuditLog.action == "deactivate"
                )
            ).all()
        )
        == 1
    )


# --- Escenario 10: la purga bancaria conserva ficha y fichero --------------------------------


def test_purga_bancaria_conserva_documento_y_fichero(
    services: SimpleNamespace, settings: Settings, session
) -> None:
    """RF-07: purgar el movimiento anula solo la referencia; ficha y fichero siguen intactos."""
    tx = _banco(session, fingerprint="rgpd-purga-banco")
    doc = services.documents.upload(
        b"%PDF-1.4 justificante de prueba", "justificante.pdf", bank_transaction_id=tx.id
    )
    session.commit()
    ruta = settings.documents_dir / doc.internal_filename
    assert ruta.exists()

    RetentionService(session).block_entity("bank_transactions", tx.id, until=PAST)
    session.commit()
    counts = RetentionService(session).purge_expired(confirm=True)
    session.commit()

    assert counts["retention_bank_transactions"] == 1
    assert session.get(BankTransaction, tx.id) is None
    fila = session.get(Document, doc.id)
    assert fila is not None
    assert fila.bank_transaction_id is None
    assert ruta.exists()


# --- Escenario 11: el bloqueo alcanza a las lecturas que lo ignoraban ------------------------


def test_operacion_y_documento_bloqueados_quedan_fuera_de_lecturas(
    services: SimpleNamespace, settings: Settings, session, tmp_path: Path
) -> None:
    """RF-09: operación bloqueada fuera de detalle, listado, resumen y exportación; documento fuera
    de la ficha bancaria y de `DocumentService.get_document`, sin alterar los totales del resumen."""
    op = services.operations.create_operation(
        OperationCreate(
            operation_type="other",
            occurred_at=datetime.now(UTC),
            eur_amount=Decimal("10.00"),
            description="Regalo bloqueado",
        )
    )
    tx_normal = _banco(session, fingerprint="rgpd-lectura-normal", description="Nómina")
    tx_bloqueado = _banco(session, fingerprint="rgpd-lectura-bloqueada", description="Alquiler")
    doc_bloqueado = services.documents.upload(
        b"%PDF-1.4 adjunto bloqueado", "bloqueado.pdf", bank_transaction_id=tx_normal.id
    )
    doc_visible = services.documents.upload(
        b"%PDF-1.4 adjunto visible", "visible.pdf", bank_transaction_id=tx_normal.id
    )
    session.commit()
    retention = RetentionService(session)
    retention.block_entity("operations", op.id, until=PAST)
    retention.block_entity("bank_transactions", tx_bloqueado.id, until=PAST)
    retention.block_entity("documents", doc_bloqueado.id, until=PAST)
    session.commit()

    assert services.operations.get_operation(op.id) is None
    assert op.id not in [fila.id for fila in services.operations.list_operations()]
    resumen = services.accounting.dashboard_summary()
    assert resumen["operations_this_month"] == 0
    # El movimiento bloqueado no cuenta como sin emparejar; el normal sí.
    assert resumen["unmatched_movements"]["bank_transactions"] == 1

    detalle = BankSyncService(session, settings).get_transaction(tx_normal.id)
    assert [doc["id"] for doc in detalle["documents"]] == [doc_visible.id]
    with pytest.raises(NotFoundError):
        services.documents.get_document(doc_bloqueado.id)
    assert services.documents.get_document(doc_visible.id).id == doc_visible.id

    out = tmp_path / "operaciones.csv"
    export_operations(session, out)
    assert op.id not in out.read_text(encoding="utf-8-sig")


# --- Escenario 12: wallets y audit_log con su columna propia ---------------------------------


def test_wallets_y_audit_log_usan_su_columna_propia(services: SimpleNamespace, session) -> None:
    """RF-08: block_entity marca la columna blocked_until propia sin fila en retention_blocks,
    no duplica el asiento si ya cubre la fecha y la purga de la cabeza destruye la fila al vencer."""
    registry = WalletRegistryService(session)
    creada = registry.register_wallet(
        WalletCreate(
            alias="Propia",
            address=CARTERA,
            chain_ids=[BASE_CHAIN],
            tokens=[WalletTokenInput(chain_id=BASE_CHAIN, contract_address=CONTRATO_BASE)],
        ),
        reason="prueba",
    )
    session.commit()
    retention = RetentionService(session)

    assert retention.block_entity("wallets", creada["id"], until=PAST) is None
    session.commit()
    wallet = session.get(Wallet, creada["id"])
    assert wallet is not None
    assert wallet.blocked_until == PAST
    assert (
        session.scalars(select(RetentionBlock).where(RetentionBlock.entity_type == "wallets")).all()
        == []
    )
    asientos = select(AuditLog).where(AuditLog.entity_type == "wallet", AuditLog.action == "block")
    assert len(session.scalars(asientos).all()) == 1

    # La ruta propia no duplica el asiento cuando blocked_until ya cubre la fecha pedida.
    retention.block_entity("wallets", creada["id"], until=PAST)
    session.commit()
    assert len(session.scalars(asientos).all()) == 1

    # La cabeza de carteras la destruye al vencer: baja lógica y purga tras el plazo.
    resultado = registry.deactivate_wallet(creada["id"], confirm=True)
    session.commit()
    counts = RetentionService(session).purge_expired(
        now=resultado["blocked_until"] + timedelta(days=1), confirm=True
    )
    session.commit()
    assert counts["wallets"] == 1
    assert session.get(Wallet, creada["id"]) is None

    # audit_log: marca en su columna, sin fila en retention_blocks y destruida al vencer.
    operacion = services.operations.create_operation(
        OperationCreate(
            operation_type="other",
            occurred_at=datetime.now(UTC),
            description="Operación para auditoría",
        )
    )
    session.commit()
    crear = session.scalars(
        select(AuditLog).where(AuditLog.entity_type == "operation", AuditLog.action == "create")
    ).one()
    assert retention.block_entity("audit_log", crear.id, until=PAST) is None
    session.commit()
    assert session.get(AuditLog, crear.id).blocked_until == PAST
    assert (
        session.scalars(
            select(RetentionBlock).where(RetentionBlock.entity_type == "audit_log")
        ).all()
        == []
    )
    with pytest.raises(DomainError, match="confirmación"):
        retention.purge_expired()
    retention.purge_expired(confirm=True)
    session.commit()
    assert session.get(AuditLog, crear.id) is None
    assert session.get(Operation, operacion.id) is not None
