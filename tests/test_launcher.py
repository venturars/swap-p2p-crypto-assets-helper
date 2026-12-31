"""Arranque local con JUPYTER_TOKEN en .env sin exponer secretos."""

from __future__ import annotations

import re
import stat
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from crypto_manager.config.settings import Settings
from crypto_manager.ui import launcher
from crypto_manager.ui.launcher import ensure_jupyter_token

pytestmark = [pytest.mark.ui]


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


def test_comando_y_url_abren_la_raiz_de_jupyterlab(settings: Settings) -> None:
    from crypto_manager.ui.launcher import dashboard_url, jupyter_command, ui_root

    cmd = jupyter_command(settings)
    assert f"--ServerApp.root_dir={ui_root()}" in cmd
    assert ui_root().name == "ui" and ui_root().parts[-3:] == ("src", "crypto_manager", "ui")
    assert dashboard_url(8888, "token-de-prueba") == (
        "http://127.0.0.1:8888/lab?token=token-de-prueba"
    )
    assert "dashboard" not in dashboard_url(8888, "token-de-prueba")


def test_sonda_de_raiz_es_un_fichero_existente_de_ui(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from crypto_manager.ui import launcher

    pedidas: list[str] = []

    def responder(url: str, **_kwargs: object) -> SimpleNamespace:
        pedidas.append(url)
        return SimpleNamespace(status_code=200)

    monkeypatch.setattr(launcher.requests, "get", responder)
    assert launcher._server_ready(8899, "token-de-prueba", timeout=0.5) is True

    assert len(pedidas) == 1
    assert pedidas[0].startswith("http://127.0.0.1:8899/api/contents/")
    sonda = pedidas[0].removeprefix("http://127.0.0.1:8899/api/contents/").split("?")[0]
    assert "dashboard" not in sonda
    assert (launcher.ui_root() / sonda).is_file()


def test_servidor_en_otra_raiz_se_detecta(monkeypatch) -> None:
    from types import SimpleNamespace

    from crypto_manager.ui import launcher

    monkeypatch.setattr(
        launcher.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=404)
    )
    with pytest.raises(RuntimeError, match="otra raíz"):
        launcher._server_ready(8899, "token-de-prueba", timeout=0.5)


def test_ensure_jupyter_token_genera_y_guarda_con_0600(tmp_path: Path, settings: Settings) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("APP_ENV=test\n", encoding="utf-8")
    cfg = settings.model_copy(update={"jupyter_token": ""})

    token = ensure_jupyter_token(cfg, env_path=env_path)
    assert f"JUPYTER_TOKEN={token}" in env_path.read_text(encoding="utf-8")
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600


def test_start_jupyterlab_no_abre_navegador_si_no_responde(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = settings.model_copy(update={"jupyter_port": 8891, "jupyter_token": "token-prueba"})
    browser = MagicMock()
    monkeypatch.setattr(launcher, "ensure_jupyter_token", MagicMock(return_value="token-prueba"))
    monkeypatch.setattr(launcher.subprocess, "Popen", MagicMock(return_value=MagicMock(pid=1)))
    monkeypatch.setattr(launcher, "_server_ready", MagicMock(return_value=False))
    monkeypatch.setattr(launcher.webbrowser, "open", browser)

    with pytest.raises(RuntimeError, match="no respondió"):
        launcher.start_jupyterlab(settings=cfg)
    browser.assert_not_called()
