"""Resumen de saldos: banco, efectivo y una fila por cartera activa, con su total en EUR.

Solo el saldo consulta la fuente de tipos (RF-01 y RNF-04): el tipo EUR/USD vigente sin fecha.
Si la fuente no responde y no hay caché, las stablecoins quedan sin valor, la cartera queda
incompleta y el total lo indica; nunca se inventa un importe. Los enlaces no cambian ningún saldo.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.config import get_settings
from crypto_manager.config.settings import Settings
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.service import (
    AccountingService,
    CashService,
    WalletService,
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

    def _wallet_row(self, wallet: dict[str, Any]) -> dict[str, Any]:
        """Fila de una cartera: etiqueta, total EUR de lo valorado, tokens pendientes y marca."""
        detail = WalletService(self.session, self.settings).wallet_summary(wallet["id"])
        eur_total = Decimal(0)
        pending: set[str] = set()
        for network in detail["by_network"]:
            for asset in network["assets"]:
                if asset["eur_value"] is not None:
                    eur_total += asset["eur_value"]
                elif asset["saldo"] != 0:
                    pending.add(asset["asset"])
        alias = (wallet["alias"] or "").strip()
        address = wallet["display_address"]
        return {
            "id": wallet["id"],
            "label": alias or f"{address[:6]}…{address[-4:]}",
            "alias": wallet["alias"],
            "display_address": address,
            "eur_total": eur_total.quantize(_CENT),
            "pending_tokens": len(pending),
            "complete": not pending,
        }

    def summary(self) -> dict[str, Any]:
        """Saldos de banco y efectivo, una fila por cartera activa y total general en EUR."""
        dashboard = AccountingService(self.session).dashboard_summary()
        eur_bank = Decimal(dashboard["eur_revolut_balance"])
        eur_cash = CashService(self.session).cash_balance()

        fx = self._current_rate()
        wallets = [
            self._wallet_row(wallet)
            for wallet in WalletService(self.session, self.settings).own_wallets()
        ]
        eur_wallets = sum((row["eur_total"] for row in wallets), Decimal(0))
        eur_total = (eur_bank + eur_cash + eur_wallets).quantize(_CENT)
        return {
            "eur_bank": eur_bank,
            "eur_cash": eur_cash,
            "wallets": wallets,
            "fx": fx,
            "eur_total": eur_total,
            "eur_total_complete": all(row["complete"] for row in wallets),
        }
