"""Interfaz local basada en ipywidgets para JupyterLab."""

from crypto_manager.ui.dashboard import build_dashboard
from crypto_manager.ui.launcher import ensure_jupyter_token, start_jupyterlab

__all__ = ["build_dashboard", "ensure_jupyter_token", "start_jupyterlab"]
