"""Resumen de saldos: banco, efectivo y cripto, con las stablecoins USD valoradas en EUR.

Solo el saldo consulta la fuente de tipos (RF-01 y RNF-04): el tipo EUR/USD vigente sin fecha.
Si la fuente no responde y no hay caché, las stablecoins quedan sin valor y el total lo indica.
Los enlaces no cambian ningún saldo.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.accounting.valuation import usd_amount_to_eur, usd_stablecoin_codes
from crypto_manager.config import get_settings
from crypto_manager.config.settings import Settings
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.service import (
    AccountingService,
    CashService,
    network_name,
)

_CENT = Decimal("0.01")


class AccountOverviewService:
    """Saldos en EUR y en unidades por cuenta, con el tipo vigente y su origen."""

    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    def _current_rate(self) -> dict[str, Any] | None:
        """Tipo EUR/USD vigente (fuente, o caché si la fuente no responde); None si no hay."""
        try:
            rate = FrankfurterFxClient(self.settings, self.session).get_rate(
                base="EUR", quote="USD"
            )
        except ExternalError:
            return None
        return {
            "rate": rate["rate"],
            "date": rate["date"],
            "source": rate["source"],
            "provider": rate["provider"],
        }

    def summary(self) -> dict[str, Any]:
        """Saldos de banco, efectivo y cripto, con total y aviso de partidas sin valorar."""
        dashboard = AccountingService(self.session).dashboard_summary()
        eur_bank = Decimal(dashboard["eur_revolut_balance"])
        eur_cash = CashService(self.session).cash_balance()

        fx = self._current_rate()
        usd_codes = usd_stablecoin_codes(self.session, self.settings)

        crypto: list[dict[str, Any]] = []
        for asset_code, data in dashboard["crypto_balances"].items():
            for chain_id, amount in data["by_chain"].items():
                amount = Decimal(amount)
                eur_value: Decimal | None = None
                if fx is not None and asset_code in usd_codes:
                    eur_value = usd_amount_to_eur(amount, fx["rate"])
                crypto.append(
                    {
                        "asset_code": asset_code,
                        "chain_id": chain_id,
                        "network": network_name(self.session, chain_id),
                        "amount": amount,
                        "eur_value": eur_value,
                    }
                )

        valued = [row["eur_value"] for row in crypto if row["eur_value"] is not None]
        eur_total = (eur_bank + eur_cash + sum(valued, Decimal(0))).quantize(_CENT)
        return {
            "eur_bank": eur_bank,
            "eur_cash": eur_cash,
            "crypto": crypto,
            "fx": fx,
            "eur_total": eur_total,
            "eur_total_complete": all(row["eur_value"] is not None for row in crypto),
        }
