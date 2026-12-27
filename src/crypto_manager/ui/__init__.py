"""Interfaz local basada en ipywidgets para JupyterLab."""

from crypto_manager.ui.bank_explorer import show_bank_explorer
from crypto_manager.ui.cash_explorer import show_cash_explorer
from crypto_manager.ui.catalog import show_catalog
from crypto_manager.ui.dashboard import build_dashboard, show_dashboard
from crypto_manager.ui.launcher import ensure_jupyter_token, start_jupyterlab
from crypto_manager.ui.wallet_explorer import show_wallet_explorer
from crypto_manager.ui.wallet_registry import show_wallet_registry

__all__ = [
    "build_dashboard",
    "show_bank_explorer",
    "show_cash_explorer",
    "show_catalog",
    "ensure_jupyter_token",
    "show_dashboard",
    "show_wallet_explorer",
    "show_wallet_registry",
    "start_jupyterlab",
]
