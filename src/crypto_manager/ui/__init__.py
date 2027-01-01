"""Interfaz local basada en ipywidgets para JupyterLab."""

from crypto_manager.ui.accounts_hub import show_accounts_hub
from crypto_manager.ui.bank_explorer import show_bank_explorer
from crypto_manager.ui.cash_explorer import show_cash_explorer
from crypto_manager.ui.catalog import show_catalog
from crypto_manager.ui.hot_swap import show_hot_swap
from crypto_manager.ui.launcher import ensure_jupyter_token, start_jupyterlab
from crypto_manager.ui.wallet_explorer import show_wallet_explorer
from crypto_manager.ui.wallet_registry import show_wallet_registry

__all__ = [
    "show_accounts_hub",
    "show_bank_explorer",
    "show_cash_explorer",
    "show_catalog",
    "show_hot_swap",
    "ensure_jupyter_token",
    "show_wallet_explorer",
    "show_wallet_registry",
    "start_jupyterlab",
]
