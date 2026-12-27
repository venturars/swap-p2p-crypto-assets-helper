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


def jupyter_command(settings: Settings) -> list[str]:
    """Comando de arranque con raíz en `ui/`; el token va solo en `JUPYTER_TOKEN`."""
    return [
        sys.executable,
        "-m",
        "jupyterlab",
        "--ip=127.0.0.1",
        f"--port={settings.jupyter_port}",
        f"--ServerApp.root_dir={ui_root()}",
        "--no-browser",
    ]


def dashboard_url(port: int, token: str) -> str:
    """URL local de la raíz de JupyterLab con el token; la persona elige el cuaderno."""
    return f"http://127.0.0.1:{port}/lab?token={token}"


# Fichero de `ui/` que valida que el servidor sirve la raíz correcta.
_ROOT_PROBE = "launcher.py"


def _server_ready(port: int, token: str, timeout: float = 30.0) -> bool:
    """Espera a que el servidor sirva un fichero de `ui/` como raíz.

    Si el puerto ya estaba ocupado por otro Jupyter con distinta raíz, falla
    con un mensaje claro en lugar de abrir una ruta inexistente.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            response = requests.get(
                f"http://127.0.0.1:{port}/api/contents/{_ROOT_PROBE}?token={token}",
                timeout=1,
            )
            if response.status_code == 200:
                return True
            if response.status_code == 404:
                raise RuntimeError(
                    f"El puerto {port} ya tiene un servidor Jupyter con otra raíz; "
                    "ciérralo o cambia JUPYTER_PORT en .env"
                )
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
        jupyter_command(cfg),
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    if not _server_ready(port, token):
        raise RuntimeError(
            f"JupyterLab no respondió en 127.0.0.1:{port}; revisa el puerto o el entorno local"
        )
    if open_browser:
        webbrowser.open(dashboard_url(port, token))
    print(
        f"JupyterLab activo en http://127.0.0.1:{port}/lab "
        "(raíz: src/crypto_manager/ui, token cargado desde .env)"
    )
    return process.pid


if __name__ == "__main__":
    start_jupyterlab()
