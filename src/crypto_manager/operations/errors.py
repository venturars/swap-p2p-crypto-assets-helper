"""Errores de dominio tipados con código estable para la capa de servicios."""

from __future__ import annotations

from enum import StrEnum


class ErrorKind(StrEnum):
    VALIDATION = "VALIDATION"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    INTEGRIDAD = "INTEGRIDAD"
    EXTERNO = "EXTERNO"


class DomainError(ValueError):
    """Error de dominio con código legible, categoría y mensaje saneado."""

    kind: ErrorKind = ErrorKind.VALIDATION
    code: str = "DOMAIN_ERROR"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code


class NotFoundError(DomainError, LookupError):
    kind = ErrorKind.NOT_FOUND
    code = "NOT_FOUND"


class ConflictError(DomainError):
    kind = ErrorKind.CONFLICT
    code = "CONFLICT"


class IntegrityError(DomainError):
    kind = ErrorKind.INTEGRIDAD
    code = "INTEGRIDAD"


class ExternalError(DomainError):
    kind = ErrorKind.EXTERNO
    code = "EXTERNO"
