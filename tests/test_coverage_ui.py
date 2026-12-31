"""Cobertura de errores del lanzador de JupyterLab y su arranque local simulado."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import requests

from crypto_manager.config.settings import Settings
from crypto_manager.ui import launcher

pytestmark = [pytest.mark.ui]


def test_server_ready_devuelve_true_y_false_sin_servidor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        launcher.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=200)
    )
    assert launcher._server_ready(8899, "token-prueba", timeout=0.2) is True

    monkeypatch.setattr(launcher.requests, "get", MagicMock(side_effect=requests.ConnectionError))
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    assert launcher._server_ready(8899, "token-prueba", timeout=0.001) is False


def test_start_jupyterlab_simula_proceso_navegador_y_espera(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = settings.model_copy(update={"jupyter_port": 8890, "jupyter_token": "token-prueba"})
    proceso = MagicMock(pid=4321)
    popen = MagicMock(return_value=proceso)
    ready = MagicMock(return_value=True)
    browser = MagicMock()
    ensure = MagicMock(return_value="token-prueba")
    monkeypatch.setattr(launcher, "get_settings", lambda: cfg)
    monkeypatch.setattr(launcher, "ensure_jupyter_token", ensure)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher, "_server_ready", ready)
    monkeypatch.setattr(launcher.webbrowser, "open", browser)

    assert launcher.start_jupyterlab(settings=cfg) == 4321
    ensure.assert_called_once_with(cfg)
    ready.assert_called_once_with(8890, "token-prueba")
    browser.assert_called_once_with(launcher.dashboard_url(8890, "token-prueba"))
    args, kwargs = popen.call_args
    assert args[0] == launcher.jupyter_command(cfg)
    assert kwargs["cwd"] == launcher.ui_root()
    assert kwargs["env"]["JUPYTER_TOKEN"] == "token-prueba"
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] is launcher.subprocess.DEVNULL
    assert "token-prueba" not in capsys.readouterr().out

    assert launcher.start_jupyterlab(open_browser=False) == 4321
    assert browser.call_count == 1

    ready.return_value = False
    with pytest.raises(RuntimeError, match="JupyterLab no respondió"):
        launcher.start_jupyterlab(settings=cfg)
