"""RNF-08: los cuadernos de cuentas y de carteras conservan sus celdas y sus salidas.

Las celdas de código y sus salidas se comparan con la versión de HEAD antes de esta revisión: el
arranque no cambia y las salidas de ejecución siguen vacías o iguales.
"""

from __future__ import annotations

import json
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "crypto_manager" / "ui"

ARRANQUE_CUENTAS = "from crypto_manager.ui import show_accounts_hub\n\nshow_accounts_hub()"
ARRANQUE_CARTERAS = "from crypto_manager.ui import show_wallet_explorer\n\nshow_wallet_explorer()"


def _celdas_de_codigo(nombre: str) -> list[dict]:
    cuaderno = json.loads((UI / nombre).read_text(encoding="utf-8"))
    return [celda for celda in cuaderno["cells"] if celda["cell_type"] == "code"]


def test_cuaderno_de_cuentas_conserva_su_celda_de_arranque_y_su_salida() -> None:
    celdas = _celdas_de_codigo("accounts_hub.ipynb")

    assert ["".join(c["source"]) for c in celdas] == [ARRANQUE_CUENTAS, ""]
    assert celdas[0]["execution_count"] == 1
    salida = celdas[0]["outputs"][0]["data"]["application/vnd.jupyter.widget-view+json"]
    # Identificador del widget de la salida registrada en HEAD: no debe cambiar al revisar.
    assert salida["model_id"] == "fcffd9700e5d4b2c843426494333c2d8"


def test_cuaderno_de_carteras_conserva_su_celda_de_arranque_sin_salida() -> None:
    celdas = _celdas_de_codigo("wallet_explorer.ipynb")

    assert ["".join(c["source"]) for c in celdas] == [ARRANQUE_CARTERAS, ""]
    assert all(celda["execution_count"] is None for celda in celdas)
    assert all(celda["outputs"] == [] for celda in celdas)
