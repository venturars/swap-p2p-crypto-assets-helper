"""Los cuadernos de cuentas y de carteras conservan sus celdas y la naturaleza de sus salidas.

Las celdas de código se comparan con la fuente esperada. La primera salida de la celda de arranque
debe seguir siendo un resultado de ejecución que incluye la vista del widget de Jupyter con un
``model_id`` no vacío. Ese identificador cambia en cada arranque de Jupyter, así que no se fija su
valor, y tampoco se comprueba ``execution_count`` ni se exige que las salidas estén vacías.
"""

from __future__ import annotations

import json
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "crypto_manager" / "ui"

ARRANQUE_CUENTAS = "from crypto_manager.ui import show_accounts_hub\n\nshow_accounts_hub()"
ARRANQUE_CARTERAS = "from crypto_manager.ui import show_wallet_explorer\n\nshow_wallet_explorer()"
VISTA_WIDGET = "application/vnd.jupyter.widget-view+json"


def _celdas_de_codigo(nombre: str) -> list[dict]:
    cuaderno = json.loads((UI / nombre).read_text(encoding="utf-8"))
    return [celda for celda in cuaderno["cells"] if celda["cell_type"] == "code"]


def _vista_del_arranque(nombre: str) -> dict:
    """Payload de la vista del widget en la primera salida de la primera celda de código.

    Exige la naturaleza de la salida: una salida presente que sea ``execute_result``.
    """
    salidas = _celdas_de_codigo(nombre)[0]["outputs"]
    assert salidas, f"{nombre}: la celda de arranque no tiene salidas"
    assert salidas[0]["output_type"] == "execute_result", (
        f"{nombre}: la primera salida no es execute_result"
    )
    return salidas[0]["data"].get(VISTA_WIDGET, {})


def _asertar_vista_del_arranque(nombre: str) -> None:
    """La primera salida del arranque lleva la vista del widget con un ``model_id`` no vacío."""
    model_id = _vista_del_arranque(nombre).get("model_id")
    assert isinstance(model_id, str) and model_id, (
        f"{nombre}: falta la vista de widget o su model_id está vacío"
    )


def test_cuaderno_de_cuentas_conserva_su_celda_de_arranque_y_su_salida() -> None:
    celdas = _celdas_de_codigo("accounts_hub.ipynb")

    assert ["".join(c["source"]) for c in celdas] == [ARRANQUE_CUENTAS, ""]
    _asertar_vista_del_arranque("accounts_hub.ipynb")


def test_cuaderno_de_carteras_conserva_su_celda_de_arranque_y_su_salida() -> None:
    celdas = _celdas_de_codigo("wallet_explorer.ipynb")

    assert ["".join(c["source"]) for c in celdas] == [ARRANQUE_CARTERAS, ""]
    _asertar_vista_del_arranque("wallet_explorer.ipynb")
