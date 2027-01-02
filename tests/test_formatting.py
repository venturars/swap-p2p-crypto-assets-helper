"""Formato numérico español en la interfaz: punto de millar y coma decimal, sin float."""

from __future__ import annotations

from decimal import Decimal

import pytest

from crypto_manager.ui.formatting import (
    format_eur,
    format_number,
    format_plain,
    format_sync_counters,
)


@pytest.mark.parametrize(
    ("valor", "esperado"),
    [
        (Decimal("0"), "0"),
        (Decimal("900.00"), "900,00"),
        (Decimal("1234.56"), "1.234,56"),
        (Decimal("-1234567.89"), "-1.234.567,89"),
        (Decimal("1000000"), "1.000.000"),
        (Decimal("0.000020"), "0,000020"),
        (Decimal("1234.500000"), "1.234,500000"),
        (12345, "12.345"),
    ],
)
def test_format_number_espanol(valor: Decimal | int, esperado: str) -> None:
    """Conserva los decimales exactos del Decimal y añade punto de millar."""
    assert format_number(valor) == esperado


def test_format_number_con_decimales_fijos() -> None:
    assert format_number(Decimal("1234.5"), decimals=2) == "1.234,50"
    assert format_number(Decimal("1500"), decimals=2) == "1.500,00"
    assert format_number(Decimal("-9"), decimals=2) == "-9,00"


def test_format_eur_y_plain() -> None:
    assert format_eur(Decimal("1200")) == "1.200,00"
    assert format_eur(None) == "sin valor"
    assert format_plain(Decimal("2.5")) == "2,5"
    assert format_plain(Decimal("1000")) == "1000"


def test_format_sync_counters() -> None:
    assert (
        format_sync_counters({"inserted": 1234, "duplicates": 2})
        == "1.234 insertados, 2 duplicados"
    )
