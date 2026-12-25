"""Política fiscal configurable sobre recompra con pérdidas (CL-02)."""

from __future__ import annotations

from crypto_manager.config.settings import Settings
from crypto_manager.taxation.engine import TaxEngine


def test_politica_recompra_por_defecto_allow_loss(settings: Settings) -> None:
    assert settings.tax_repurchase_rule == "allow_loss"
    assert TaxEngine.__doc__ is not None and "allow_loss" in TaxEngine.__doc__


def test_politica_recompra_configurable(settings: Settings) -> None:
    custom = settings.model_copy(update={"tax_repurchase_rule": "defer_loss"})
    assert custom.tax_repurchase_rule == "defer_loss"
