"""Criterio común de mensajes de error saneados para la interfaz (RNF-13, RNF-16, RNF-17).

Lo usan el tablero, el cuaderno de efectivo, el registro de carteras y el catálogo (que además
enmascara URLs). Un error de validación
muestra el campo y la causa, sin valores; uno de dominio muestra su mensaje redactado; cualquier
otra excepción, incluidas las de SQLAlchemy, no muestra su texto original, porque puede llevar
los valores de la fila en ``[parameters: …]``, y muestra el mensaje genérico.
"""

from __future__ import annotations

from pydantic import ValidationError

from crypto_manager.config.logging import redact_text
from crypto_manager.operations.errors import DomainError

GENERIC_ERROR_MESSAGE = "No se pudo completar la acción. Revisa los datos y vuelve a intentarlo."


def error_message(exc: Exception) -> str:
    """Texto saneado de un error, sin valores introducidos ni texto original de la excepción."""
    if isinstance(exc, ValidationError):
        return redact_text(
            "; ".join(
                f"{'.'.join(str(part) for part in err['loc']) or 'campo'}: {err['msg']}"
                for err in exc.errors()
            )
        )
    if isinstance(exc, DomainError):
        return redact_text(exc.message)
    return GENERIC_ERROR_MESSAGE
