"""Interfaz de conciliación; reglas diferidas hasta Fase 4.

Las reglas de emparejamiento (tolerancias, ventanas temporales, pagos
fraccionados y reorgs) se definirán en Fase 4 con datos reales de extractos y
eventos on-chain, sin inventar coincidencias ni modificar importes originales.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session


class ReconciliationEngine:
    """Punto de entrada de conciliación; no implementado en Fase 1."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def suggest_matches(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 4")

    def apply_match(self, operation_id: str, candidate_ids: list[str], reason: str = "") -> None:
        raise NotImplementedError("Phase 4")

    def unmatched_summary(self) -> dict[str, Decimal | int]:
        raise NotImplementedError("Phase 4")
