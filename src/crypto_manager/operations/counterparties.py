"""Registro minimizado de contrapartes: solo alias del titular, sin NIF."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator

from crypto_manager.models import Counterparty
from crypto_manager.operations.errors import DomainError
from crypto_manager.repositories.audit import record_audit

_NIF_PATTERN = re.compile(
    r"\b(?:\d{8}[A-Z]|[XYZ]\d{7}[A-Z]|[A-HJNP-TVW]\d{7}[A-Z]|\d{9})\b", re.IGNORECASE
)


def validate_alias(alias: str) -> str:
    """Acepta solo un alias propio, sin NIF/DNI/NIE ni identificadores fiscales."""
    clean = alias.strip()
    if not clean:
        raise DomainError("El alias de contraparte no puede estar vacío")
    if len(clean) > 64:
        raise DomainError("El alias de contraparte no puede superar 64 caracteres")
    if _NIF_PATTERN.search(clean):
        raise DomainError("No se admite NIF, DNI ni NIE en el alias de contraparte")
    return clean


class CounterpartyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alias: str
    reference: str | None = None
    notes: str | None = None

    @field_validator("alias")
    @classmethod
    def check_alias(cls, value: str) -> str:
        return validate_alias(value)


class CounterpartyService:
    """Alta y consulta de alias de contraparte con auditoría."""

    def __init__(self, session: Any) -> None:
        self.session = session

    def register_alias(self, data: CounterpartyCreate, *, reason: str = "") -> Counterparty:
        existing = self.session.query(Counterparty).filter_by(name=data.alias).one_or_none()
        if existing is not None:
            return existing
        entity = Counterparty(
            name=data.alias,
            reference=data.reference,
            notes=data.notes,
            kind="alias",
        )
        self.session.add(entity)
        self.session.flush()
        record_audit(
            self.session,
            "counterparty",
            str(entity.id),
            "create",
            None,
            {"name": entity.name, "kind": entity.kind},
            reason=reason or "Alta de alias de contraparte",
        )
        self.session.flush()
        return entity
