"""Esquemas y servicios de operaciones, efectivo y resumen contable.

Los servicios se cargan al primer acceso (PEP 562) y no al importar el paquete: así
``crypto_manager.accounting.fx`` puede importar ``operations.errors`` sin entrar en un ciclo con
``operations.service``, que a su vez importa ``accounting.fx``.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementUpdate,
    OperationCreate,
    OperationType,
    OperationUpdate,
)

_LAZY_SERVICES = {"AccountingService", "CashService", "OperationService"}

__all__ = [
    "AccountingService",
    "CashMovementCreate",
    "CashMovementUpdate",
    "CashService",
    "OperationCreate",
    "OperationService",
    "OperationType",
    "OperationUpdate",
]


def __getattr__(name: str) -> Any:
    if name in _LAZY_SERVICES:
        service = import_module("crypto_manager.operations.service")
        return getattr(service, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
