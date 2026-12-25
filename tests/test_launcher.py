"""Arranque local con JUPYTER_TOKEN en .env sin exponer secretos."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from crypto_manager.config.settings import Settings
from crypto_manager.ui.launcher import ensure_jupyter_token


def test_genera_y_reutiliza_token_en_env(tmp_path: Path, settings: Settings) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("APP_ENV=test\n", encoding="utf-8")
    cfg = settings.model_copy(update={"jupyter_token": ""})

    token = ensure_jupyter_token(cfg, env_path=env_path)
    assert len(token) >= 32
    assert "JUPYTER_TOKEN=" in env_path.read_text(encoding="utf-8")
    assert ensure_jupyter_token(cfg, env_path=env_path) == token


def test_respeta_token_existente_en_env(tmp_path: Path, settings: Settings) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("JUPYTER_TOKEN=mi-token-local\n", encoding="utf-8")
    cfg = settings.model_copy(update={"jupyter_token": ""})
    assert ensure_jupyter_token(cfg, env_path=env_path) == "mi-token-local"


def test_filtro_de_secreto_no_imprime_token(tmp_path: Path, settings: Settings) -> None:
    import logging

    from crypto_manager.config.logging import RedactingFilter

    env_path = tmp_path / ".env"
    token = ensure_jupyter_token(
        settings.model_copy(update={"jupyter_token": ""}), env_path=env_path
    )
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "token=%s", (token,), None)
    assert RedactingFilter().filter(record) is True
    assert re.search(re.escape(token), record.getMessage()) is None


def test_comando_y_url_abren_directamente_en_ui(settings: Settings) -> None:
    from crypto_manager.ui.launcher import dashboard_url, jupyter_command, ui_root

    cmd = jupyter_command(settings)
    assert f"--ServerApp.root_dir={ui_root()}" in cmd
    assert ui_root().name == "ui" and ui_root().parts[-3:] == ("src", "crypto_manager", "ui")
    assert dashboard_url(8888, "token-de-prueba") == (
        "http://127.0.0.1:8888/lab/tree/dashboard.ipynb?token=token-de-prueba"
    )


def test_servidor_en_otra_raiz_se_detecta(monkeypatch) -> None:
    from types import SimpleNamespace

    from crypto_manager.ui import launcher

    monkeypatch.setattr(
        launcher.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=404)
    )
    with pytest.raises(RuntimeError, match="otra raíz"):
        launcher._server_ready(8899, "token-de-prueba", timeout=0.5)
