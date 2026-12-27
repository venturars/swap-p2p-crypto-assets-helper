"""Copia de texto al portapapeles local con herramientas del sistema, sin dependencias nuevas.

Lo usan el registro y el explorador de carteras. Solo escribe en el portapapeles del equipo
del titular: no registra el texto ni lo envía a ningún sitio.
"""

from __future__ import annotations

import shutil
import subprocess
import sys

_CLIPBOARD_TOOLS = (
    ("wl-copy",),
    ("xclip", "-selection", "clipboard"),
    ("xsel", "--clipboard", "--input"),
)


def copy_text(text: str) -> None:
    """Copia texto al portapapeles local. Lanza ``RuntimeError`` si no hay herramienta."""
    if sys.platform == "darwin":
        comando = ["pbcopy"]
    elif sys.platform.startswith("win"):
        comando = ["clip"]
    else:
        comando = next(
            (list(partes) for partes in _CLIPBOARD_TOOLS if shutil.which(partes[0])),
            [],
        )
    if not comando:
        raise RuntimeError("No hay una herramienta de portapapeles disponible en este sistema.")
    subprocess.run(comando, input=text, text=True, check=True, timeout=5)
