"""Bloqueo RGPD de tablas con datos personales, purga confirmada y exportación auditada."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, CashMovement, RetentionBlock, TransferLink
from crypto_manager.models.types import iso_utc
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.retention import RetentionService
from crypto_manager.operations.schemas import CashMovementCreate, LinkLegInput, TransferLinkCreate
from crypto_manager.operations.service import CashService
from crypto_manager.operations.transfer_links import TransferLinkService
from crypto_manager.reports.exporter import export_cash_movements
from crypto_manager.repositories.retention import is_blocked

PAST = datetime(2020, 3, 1, 10, 0, tzinfo=UTC)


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
