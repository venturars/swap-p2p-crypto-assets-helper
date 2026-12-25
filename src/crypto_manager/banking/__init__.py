"""Proveedores de banca: contrato abstracto e importación de extractos."""

from crypto_manager.banking.base import BankProvider
from crypto_manager.banking.revolut_statements import RevolutStatementProvider

__all__ = ["BankProvider", "RevolutStatementProvider"]
