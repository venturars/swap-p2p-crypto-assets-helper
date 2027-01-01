"""Interfaz local basada en ipywidgets para JupyterLab."""

from crypto_manager.ui.accounts_hub import show_accounts_hub
from crypto_manager.ui.bank_explorer import show_bank_explorer
from crypto_manager.ui.cash_explorer import show_cash_explorer
from crypto_manager.ui.catalog import show_catalog
from crypto_manager.ui.launcher import ensure_jupyter_token, start_jupyterlab
from crypto_manager.ui.transfers_hub import show_transfers_hub
from crypto_manager.ui.wallet_explorer import show_wallet_explorer
from crypto_manager.ui.wallet_registry import show_wallet_registry

__all__ = [
    "ensure_jupyter_token",
    "show_accounts_hub",
    "show_bank_explorer",
    "show_cash_explorer",
    "show_catalog",
    "show_transfers_hub",
    "show_wallet_explorer",
    "show_wallet_registry",
    "start_jupyterlab",
]
