"""Andamiaje compartido de comprobación de los cuadernos versionados.

Los siete cuadernos de ``src/crypto_manager/ui/`` son raíces de composición. Este helper lee el
``.ipynb`` versionado, lista sus celdas y exige que la salida del arranque sea un ``execute_result``
con la vista del widget (``application/vnd.jupyter.widget-view+json``) y un ``model_id`` no vacío.
El identificador cambia en cada arranque de Jupyter, así que no se fija su valor, y tampoco se
comprueba ``execution_count`` ni se exige que las salidas estén vacías: los cuadernos proceden de
ejecuciones locales.
"""

from __future__ import annotations

import json
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "crypto_manager" / "ui"

VISTA_WIDGET = "application/vnd.jupyter.widget-view+json"


def _celdas(nombre: str, tipo: str) -> list[dict]:
    cuaderno = json.loads((UI / f"{nombre}.ipynb").read_text(encoding="utf-8"))
    return [celda for celda in cuaderno["cells"] if celda["cell_type"] == tipo]


def celdas_de_codigo(nombre: str) -> list[str]:
    """Fuentes de las celdas de código del cuaderno versionado ``nombre``."""
    return ["".join(celda["source"]) for celda in _celdas(nombre, "code")]


def celdas_markdown(nombre: str) -> list[str]:
    """Fuentes de las celdas de markdown del cuaderno versionado ``nombre``."""
    return ["".join(celda["source"]) for celda in _celdas(nombre, "markdown")]


def orden_de_celdas(nombre: str) -> list[str]:
    """Tipos de las celdas del cuaderno versionado ``nombre``, en su orden real."""
    cuaderno = json.loads((UI / f"{nombre}.ipynb").read_text(encoding="utf-8"))
    return [celda["cell_type"] for celda in cuaderno["cells"]]


def comprobar_arranque(nombre: str) -> None:
    """La primera salida de la primera celda de código es un ``execute_result`` con la vista del
    widget y un ``model_id`` no vacío."""
    codigo = _celdas(nombre, "code")
    assert codigo, f"{nombre}: el cuaderno no tiene celdas de código"
    salidas = codigo[0].get("outputs", [])
    assert salidas, f"{nombre}: la celda de arranque no tiene salidas"
    assert salidas[0]["output_type"] == "execute_result", (
        f"{nombre}: la primera salida no es execute_result"
    )
    model_id = salidas[0]["data"].get(VISTA_WIDGET, {}).get("model_id")
    assert isinstance(model_id, str) and model_id, (
        f"{nombre}: falta la vista de widget o su model_id está vacío"
    )
