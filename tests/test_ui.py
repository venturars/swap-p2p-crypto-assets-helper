"""Contratos de exports de la capa de presentación tras retirar el tablero."""

from __future__ import annotations

from pathlib import Path

import pytest

pytestmark = [pytest.mark.ui]


def test_tablero_retirado_no_se_exporta() -> None:
    import importlib.util

    import crypto_manager.ui as ui

    assert "build_dashboard" not in ui.__all__
    assert "show_dashboard" not in ui.__all__
    assert not hasattr(ui, "build_dashboard")
    assert not hasattr(ui, "show_dashboard")
    with pytest.raises(ImportError):
        from crypto_manager.ui import build_dashboard  # noqa: F401
    assert importlib.util.find_spec("crypto_manager.ui.dashboard") is None
    assert not (Path(ui.__file__).parent / "dashboard.py").exists()
    assert not (Path(ui.__file__).parent / "dashboard.ipynb").exists()


def test_cuadernos_restantes_siguen_exportados() -> None:
    import crypto_manager.ui as ui

    esperados = {
        "show_bank_explorer",
        "show_cash_explorer",
        "show_catalog",
        "show_wallet_explorer",
        "show_wallet_registry",
        "ensure_jupyter_token",
        "start_jupyterlab",
    }
    assert esperados <= set(ui.__all__)
    for nombre in esperados:
        assert callable(getattr(ui, nombre)), nombre


def test_criterio_comun_de_mensajes_de_error() -> None:
    # RNF-13 y RNF-16: validación con campo sin valores; dominio redactado; resto genérico.
    from decimal import Decimal

    from pydantic import BaseModel, ValidationError

    from crypto_manager.operations import errors
    from crypto_manager.ui import errors as ui_errors

    class Modelo(BaseModel):
        importe: Decimal

    try:
        Modelo(importe="no-numero-987")
    except ValidationError as exc:
        validacion = ui_errors.error_message(exc)
    assert validacion.startswith("importe:")
    assert "no-numero-987" not in validacion

    dominio = ui_errors.error_message(errors.DomainError("Fallo con api_key=clave-secreta-321"))
    assert "clave-secreta-321" not in dominio
    assert dominio.startswith("Fallo con")

    mapeado = ui_errors.error_message(
        errors.DomainError("Sin tipo para 2026-01-01", code="SIN_TIPO_EUR")
    )
    assert "Sin tipo EUR/USD" in mapeado
    assert "2026-01-01" not in mapeado
    assert ui_errors.error_message(errors.NotFoundError("Fila X")) == "Fila X"

    generico = ui_errors.error_message(RuntimeError("texto original con valor-999"))
    assert generico == ui_errors.GENERIC_ERROR_MESSAGE
    assert "valor-999" not in generico
