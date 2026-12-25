"""Arranque local de JupyterLab con token leído de .env (sin exponerlo)."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

import requests

from crypto_manager.config.plan_lifecycle import project_root
from crypto_manager.config.settings import Settings, get_settings

_ENV_FILE = ".env"


def _read_env_token(env_path: Path) -> str:
    if not env_path.is_file():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.startswith("JUPYTER_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""


def _write_env_token(env_path: Path, token: str) -> None:
    lines = [
        line
        for line in (
            env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
        )
        if not line.startswith("JUPYTER_TOKEN=")
    ]
    lines.append(f"JUPYTER_TOKEN={token}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        env_path.chmod(0o600)
    except OSError:
        pass


def ensure_jupyter_token(settings: Settings | None = None, *, env_path: Path | None = None) -> str:
    """Devuelve `JUPYTER_TOKEN` de .env, o genera uno y lo guarda si no existe."""
    cfg = settings or get_settings()
    path = Path(env_path) if env_path is not None else project_root() / _ENV_FILE
    token = cfg.jupyter_token.strip() or _read_env_token(path)
    if not token:
        token = secrets.token_urlsafe(32)
        _write_env_token(path, token)
        get_settings.cache_clear()
    return token


def ui_root() -> Path:
    """Directorio que JupyterLab sirve como raíz: la capa de presentación."""
    return project_root() / "src" / "crypto_manager" / "ui"


def jupyter_command(settings: Settings, token: str) -> list[str]:
    """Comando de arranque con raíz en `ui/` y token inyectado por entorno."""
    return [
        sys.executable,
        "-m",
        "jupyterlab",
        "--ip=127.0.0.1",
        f"--port={settings.jupyter_port}",
        f"--ServerApp.token={token}",
        f"--ServerApp.root_dir={ui_root()}",
        "--no-browser",
    ]


def dashboard_url(port: int, token: str) -> str:
    """URL local que abre directamente `dashboard.ipynb` con el token."""
    return f"http://127.0.0.1:{port}/lab/tree/dashboard.ipynb?token={token}"


def _server_ready(port: int, timeout: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = requests.get(
                f"http://127.0.0.1:{port}/lab", timeout=1, allow_redirects=False
            )
            if response.status_code in (200, 302):
                return True
        except requests.RequestException:
            pass
        time.sleep(0.3)
    return False


def start_jupyterlab(*, open_browser: bool = True, settings: Settings | None = None) -> int:
    """Lanza JupyterLab solo en 127.0.0.1 con el token de .env.

    El token nunca se imprime ni se guarda en la salida del cuaderno; solo se
    pasa al proceso en su entorno y, si se abre el navegador, en la URL local.
    """
    cfg = settings or get_settings()
    token = ensure_jupyter_token(cfg)
    port = cfg.jupyter_port
    env = os.environ.copy()
    env["JUPYTER_TOKEN"] = token
    root = ui_root()
    process = subprocess.Popen(
        jupyter_command(cfg, token),
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if not _server_ready(port):
        raise RuntimeError(
            f"JupyterLab no respondió en 127.0.0.1:{port}; revisa el puerto o el entorno local"
        )
    if open_browser:
        webbrowser.open(dashboard_url(port, token))
    print(
        f"JupyterLab activo en http://127.0.0.1:{port}/lab/tree/dashboard.ipynb "
        "(raíz: src/crypto_manager/ui, token cargado desde .env)"
    )
    return process.pid


if __name__ == "__main__":
    start_jupyterlab()
