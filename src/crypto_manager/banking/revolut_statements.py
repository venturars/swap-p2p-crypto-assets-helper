"""Proveedor de extractos de Revolut (importación diferida a Fase 3).

El acceso directo a la API de Revolut requiere ser TPP autorizado eIDAS/PSD2
con consentimiento del titular; no se implementa scraping ni se guardan
credenciales bancarias. La alternativa prevista es importar extractos CSV/XLSX
descargados manualmente por la persona usuaria, con detección de duplicados y
trazabilidad hasta el fichero de origen. Esa importación llega en Fase 3: los
métodos de red y ``import_file`` son placeholders explícitos.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from crypto_manager.banking.base import BankProvider


class RevolutStatementProvider(BankProvider):
    """Placeholder de Fase 3 para Revolut; no finge parsing ni conexión."""

    PROVIDER_NAME = "revolut"

    def connect(self) -> None:
        raise NotImplementedError("Phase 3")

    def get_accounts(self) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 3")

    def get_balances(self) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 3")

    def get_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        raise NotImplementedError("Phase 3")

    def sync_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> dict[str, Decimal | int]:
        raise NotImplementedError("Phase 3")

    def get_connection_status(self) -> dict[str, Any]:
        return {"provider": self.PROVIDER_NAME, "status": "phase_3_pending", "connected": False}

    def disconnect(self) -> None:
        raise NotImplementedError("Phase 3")

    def import_file(self, path: Path | str) -> list[dict[str, Any]]:
        """Placeholder: el parsing de extractos CSV/XLSX se implementa en Fase 3."""
        raise NotImplementedError("Phase 3")
