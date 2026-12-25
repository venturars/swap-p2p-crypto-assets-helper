"""Interfaz fiscal; sin reglas inventadas hasta verificar fuentes en Fase 5.

Los criterios de clasificación, lotes, coste de adquisición, comisiones y tipos
de cambio se implementarán únicamente tras contrastar la normativa aplicable
(ES/UE) y la documentación oficial de la AEAT. Ningún cálculo de esta fase
constituye asesoramiento fiscal.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session


class TaxEngine:
    """Motor fiscal (Fase 5).

    Política CL-02 por defecto (`TAX_REPURCHASE_RULE=allow_loss`): las ventas a
    pérdidas de criptoactivos computan la pérdida en el ejercicio de la entrega
    y una recompra posterior abre un lote nuevo con fecha y coste de recompra.
    Requiere operación real, a precio de mercado, trazable, documentada, con
    lógica económica y sin simulación (art. 16 Ley 58/2003). `defer_loss` permite
    diferir la pérdida si se configura.
    """

    """Punto de entrada de fiscalidad; no implementado en Fase 1."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def build_tax_lots(self, tax_year: int) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 5")

    def build_tax_events(self, tax_year: int) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 5")

    def summary(self, tax_year: int) -> dict[str, Any]:
        raise NotImplementedError("Phase 5")
