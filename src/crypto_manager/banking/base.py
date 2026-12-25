"""Interfaz de proveedor bancario sin credenciales ni scraping."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import date
from decimal import Decimal
from typing import Any


class BankProvider(ABC):
    """Contrato para proveedores de banca.

    El acceso a cuentas vía Open Banking en la UE requiere un TPP autorizado
    bajo eIDAS (PSD2) con consentimiento explícito del titular. Esta aplicación
    no almacena credenciales bancarias ni realiza scraping: en Fase 3 se
    soportará la importación de extractos CSV/XLSX facilitados por el usuario.
    """

    @abstractmethod
    def connect(self) -> None:
        """Establece la conexión autorizada con el proveedor, si aplica."""

    @abstractmethod
    def get_accounts(self) -> list[dict[str, Any]]:
        """Devuelve las cuentas disponibles con identificadores no sensibles."""

    @abstractmethod
    def get_balances(self) -> list[dict[str, Any]]:
        """Devuelve saldos por cuenta usando Decimal para importes."""

    @abstractmethod
    def get_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> list[dict[str, Any]]:
        """Devuelve movimientos en el rango solicitado con importes Decimal."""

    @abstractmethod
    def sync_transactions(
        self, start_date: date | None = None, end_date: date | None = None
    ) -> dict[str, Decimal | int]:
        """Sincroniza transacciones en BD y devuelve contadores del lote."""

    @abstractmethod
    def get_connection_status(self) -> dict[str, Any]:
        """Devuelve el estado de conexión sin exponer secretos."""

    @abstractmethod
    def disconnect(self) -> None:
        """Cierra la conexión y revoca cualquier sesión local."""
