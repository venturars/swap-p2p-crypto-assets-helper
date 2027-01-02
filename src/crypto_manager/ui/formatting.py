"""Formato numérico español para la interfaz: punto de millar y coma decimal.

No pasa por `float`: trabaja sobre `Decimal` o cadena para conservar la precisión exacta de
importes y cantidades cripto. Los identificadores, fechas y hashes no se formatean aquí.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal

_THOUSANDS = re.compile(r"(?<!^)(?=(\d{3})+$)")


def format_number(value: Decimal | int | str, *, decimals: int | None = None) -> str:
    """Devuelve el número con punto de millar y coma decimal.

    Con ``decimals=None`` conserva las cifras decimales exactas del valor; con un número
    cuantiza a esa escala con ``ROUND_HALF_UP`` y muestra siempre los decimales pedidos.
    """
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    negative = number < 0
    absolute = abs(number)
    if decimals is not None:
        absolute = absolute.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    text = format(absolute, "f")
    whole, sep, fraction = text.partition(".")
    whole = _THOUSANDS.sub(".", whole)
    sign = "-" if negative else ""
    if decimals is not None or sep:
        return f"{sign}{whole},{fraction}"
    return f"{sign}{whole}"


def format_eur(value: Decimal | int | str | None) -> str:
    """Importe en EUR a dos decimales, con punto de millar y coma decimal."""
    return "sin valor" if value is None else format_number(value, decimals=2)


def format_plain(value: Decimal | int | str) -> str:
    """Decimal legible sin separador de millar y con coma decimal, para campos de entrada."""
    number = value if isinstance(value, Decimal) else Decimal(str(value))
    text = format(number.normalize(), "f")
    return text.replace(".", ",")


def format_sync_counters(sync: object) -> str:
    """Resume los contadores de una sincronización con números en formato español."""
    if isinstance(sync, dict):
        labels = {"inserted": "insertados", "duplicates": "duplicados", "skipped": "omitidos"}
        return ", ".join(
            f"{format_number(value)} {labels.get(str(key), key)}" for key, value in sync.items()
        )
    if isinstance(sync, (int, Decimal)):
        return format_number(sync)
    return str(sync)
