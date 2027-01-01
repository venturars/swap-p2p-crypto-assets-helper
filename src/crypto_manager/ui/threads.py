"""Despacho de actualizaciones de widgets al hilo principal del kernel de Jupyter."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

Order = Callable[[], None]


def main_thread_dispatcher(
    dispatcher: Callable[[Order], None] | None = None,
) -> Callable[[Order], None]:
    """Devuelve una función que ejecuta ``orden`` en el hilo principal.

    Se llama desde el hilo principal (al crear el hilo o temporizador de trabajo) para capturar
    el loop del kernel. Sin loop ni despachador inyectado, ejecuta directamente: así funcionan
    las pruebas sin Jupyter.
    """
    try:
        loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    def run(orden: Order) -> None:
        if dispatcher is not None:
            dispatcher(orden)
        elif loop is not None:
            loop.call_soon_threadsafe(orden)
        else:
            orden()

    return run
