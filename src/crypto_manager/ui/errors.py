"""Criterio común de mensajes de error saneados para la interfaz.

Un error de validación muestra el campo y la causa, sin valores; uno de dominio muestra un
mensaje estable por código cuando existe y, si no, su texto redactado y sin URLs; cualquier otra
excepción, incluidas las de SQLAlchemy, no muestra su texto original, porque puede llevar los
valores de la fila en ``[parameters: …]``, y muestra el mensaje genérico.
"""

from __future__ import annotations

import re

from pydantic import ValidationError

from crypto_manager.config.logging import redact_text
from crypto_manager.operations.errors import DomainError

_URL_PATTERN = re.compile(r"https?://\S+")

GENERIC_ERROR_MESSAGE = "No se pudo completar la acción. Revisa los datos y vuelve a intentarlo."

# Mensajes estables por código de dominio: no repiten valores introducidos ni datos de la base.
# Solo se mapean códigos inequívocos. Los códigos de validación de campo reutilizados por
# varios formularios (FILTRO_NO_VALIDO, TIPO_NO_VALIDO, MOVIMIENTO_NO_VALIDO, …) conservan el
# mensaje saneado del servicio, que nombra el campo o el motivo concreto.
ERROR_MESSAGES: dict[str, str] = {
    "ACTIVO_SIN_PRECIO": "El activo no tiene un identificador de precios configurado.",
    "ACTIVO_SIN_VALOR_EUR": "Solo se valoran importes en EUR y stablecoins USD configuradas.",
    "ALIAS_NO_VALIDO": "El alias de la cartera no es válido.",
    "ASSET_DUPLICADO": "Ya existe un token con ese código de activo.",
    "AUTORIDAD_REQUERIDA": "Indique la autoridad que solicita los datos bloqueados.",
    "CARTERA_NO_ENCONTRADA": "La cartera no existe o está dada de baja.",
    "CATALOGO_NO_ENCONTRADO": "La red o el token no está en el catálogo.",
    "CLAVE_RESPALDO_REQUERIDA": "Configure BACKUP_ENCRYPTION_KEY en .env para crear o restaurar copias.",
    "CONFIRMACION_REQUERIDA": "Esta acción exige confirmación explícita.",
    "ENLACE_INACTIVO": "El enlace está dado de baja.",
    "ENLACE_INCOMPLETO": "El enlace no tiene sus dos movimientos.",
    "ENTIDAD_NO_BLOQUEABLE": "Ese tipo de dato no admite bloqueo RGPD.",
    "MOVIMIENTO_YA_ENLAZADO": "El movimiento ya está en otro enlace activo.",
    "NOTA_NO_VALIDA": "La nota supera los 500 caracteres o contiene NIF, DNI, NIE o IBAN.",
    "PORTAPAPELES_NO_DISPONIBLE": "No hay una herramienta de portapapeles disponible en este sistema.",
    "RED_DUPLICADA": "Ya existe una red con ese chain_id o nombre.",
    "RED_INACTIVA": "La red está dada de baja en el catálogo.",
    "RED_NO_VALIDA_PARA_CARTERA": "La red no pertenece a la cartera seleccionada.",
    "RED_OBLIGATORIA": "La cartera necesita al menos una red.",
    "SIN_SESION_AIS": "No hay sesión AIS. Use «Iniciar autorización» antes de sincronizar.",
    "SIN_TIPO_EUR": "Sin tipo EUR/USD para esa fecha; fíjelo en «Conciliación de tipos» del cuaderno de carteras.",
    "TOKEN_DUPLICADO": "Ya existe ese token en la red.",
    "TOKEN_FUERA_DE_RED": "El token pertenece a una red que no sigue la cartera.",
    "TOKEN_NO_REGISTRADO": "El token no está registrado para esa red en el catálogo.",
    "YA_ACTIVO": "El elemento ya está activo.",
    "YA_DADA_DE_BAJA": "El elemento ya está dado de baja.",
}


def mask_urls(text: str) -> str:
    """Sustituye cualquier URL por ``<endpoint>`` antes de redactar credenciales."""
    return redact_text(_URL_PATTERN.sub("<endpoint>", text))


def error_message(exc: Exception) -> str:
    """Texto saneado de un error, sin valores introducidos ni texto original de la excepción."""
    if isinstance(exc, ValidationError):
        return mask_urls(
            "; ".join(
                f"{'.'.join(str(part) for part in err['loc']) or 'campo'}: {err['msg']}"
                for err in exc.errors()
            )
        )
    if isinstance(exc, DomainError):
        mapped = ERROR_MESSAGES.get(exc.code)
        return mask_urls(mapped) if mapped is not None else mask_urls(exc.message)
    # Los errores controlados del proveedor AIS llevan un mensaje propio sin datos del ASPSP.
    if getattr(exc, "code", None) == "AIS_EXTERNO":
        return mask_urls(redact_text(str(exc)))
    return GENERIC_ERROR_MESSAGE
