"""Comprobación única por raíz de composición: celda de arranque y salida con vista del widget.

Cada uno de los siete cuadernos de ``src/crypto_manager/ui/`` conserva una única celda de arranque
que importa y llama a la función ``show_`` del módulo, y su primera salida sigue siendo un
``execute_result`` con la vista del widget de Jupyter y un ``model_id`` no vacío. El andamiaje vive
en ``cuaderno_helpers``, que no fija el ``model_id``, no comprueba ``execution_count`` ni exige
salidas vacías: los cuadernos proceden de ejecuciones locales.
"""

from __future__ import annotations

import pytest
from cuaderno_helpers import celdas_de_codigo, comprobar_arranque

pytestmark = [pytest.mark.cuadernos]

CUADERNOS = (
    "accounts_hub",
    "bank_explorer",
    "cash_explorer",
    "catalog",
    "transfers_hub",
    "wallet_explorer",
    "wallet_registry",
)


@pytest.mark.parametrize("nombre", CUADERNOS)
def test_cuaderno_arranca_con_su_raiz_de_composicion(nombre: str) -> None:
    fuentes = [fuente for fuente in celdas_de_codigo(nombre) if fuente.strip()]

    assert len(fuentes) == 1, f"{nombre}: queda una única celda de arranque con contenido"
    assert fuentes[0] == f"from crypto_manager.ui import show_{nombre}\n\nshow_{nombre}()"
    comprobar_arranque(nombre)
