"""Política de minimización: alias propio de contraparte sin NIF."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import AuditLog, Counterparty
from crypto_manager.operations.counterparties import CounterpartyCreate, CounterpartyService


def test_registra_alias_y_audita(session: Session) -> None:
    service = CounterpartyService(session)
    entity = service.register_alias(CounterpartyCreate(alias="Comprador-01"))
    assert entity.name == "Comprador-01"
    assert entity.kind == "alias"
    assert session.scalars(select(Counterparty)).all() == [entity]
    assert session.scalars(select(AuditLog)).first() is not None
    # Idempotente
    assert service.register_alias(CounterpartyCreate(alias="Comprador-01")).id == entity.id


@pytest.mark.parametrize("alias", ["12345678Z", "X1234567L", "Vendedor 12345678Z", "   ", "A" * 65])
def test_rechaza_nif_y_alias_invalidos(alias: str) -> None:
    with pytest.raises(ValidationError):
        CounterpartyCreate(alias=alias)
