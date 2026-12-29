"""Conciliación de tipos EUR/USD: movimientos on-chain en stablecoin sin tipo para su fecha (RF-49).

Lista los movimientos confirmados de carteras activas que pagan o cobran una stablecoin USD
configurada y que no tienen tipo EUR/USD resoluble: ni en ``exchange_rates`` (caché de la fuente
configurada o manual, con fecha efectiva igual o anterior) ni en la fuente para su fecha.

Para cada fecha local sin tipo en caché consulta la fuente una sola vez dentro de la llamada. Si la
fuente responde con tipo, el movimiento no aparece y el tipo queda guardado con su fecha efectiva.
Si la fuente falla para una fecha, no se inventa tipo: el movimiento sigue en la lista y la fecha
aparece en ``source_errors``. Guarda el tipo manual de una fecha delegando en
``accounting.fx.save_manual_rate``. La UI de ``wallet_explorer`` usa este servicio y no importa
modelos ni Web3.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient, save_manual_rate
from crypto_manager.accounting.valuation import has_local_rate, usd_stablecoin_codes
from crypto_manager.config import get_settings
from crypto_manager.config.settings import Settings
from crypto_manager.models import Asset, BlockchainTransaction, CatalogNetwork, Wallet
from crypto_manager.models.types import as_utc, to_madrid
from crypto_manager.operations.errors import ExternalError


class RateSource(Protocol):
    """Lo que la conciliación necesita de un cliente de tipos: consultar una fecha."""

    def get_rate(
        self, rate_date: date | None = None, *, base: str = "EUR", quote: str = "USD"
    ) -> dict[str, Any]: ...


class FxConciliationService:
    """Movimientos sin tipo EUR/USD y guardado del tipo manual de una fecha."""

    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        fx_client: RateSource | None = None,
    ) -> None:
        self.session = session
        self.settings = settings or get_settings()
        self.fx_client = fx_client

    def missing_rate_report(self) -> dict[str, Any]:
        """Movimientos sin tipo y fechas en las que la fuente no respondió.

        Devuelve ``rows`` (movimientos sin tipo, por fecha e id) y ``source_errors`` (fechas, en
        ISO, cuya consulta a la fuente falló; sus movimientos siguen en ``rows`` sin tipo).
        """
        stablecoins = usd_stablecoin_codes(self.session, self.settings)
        if not stablecoins:
            return {"rows": [], "source_errors": []}
        rows = self.session.execute(
            select(BlockchainTransaction, Asset.code)
            .join(Asset, BlockchainTransaction.asset_id == Asset.id)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(
                BlockchainTransaction.confirmation_status == "confirmed",
                BlockchainTransaction.reorged_at.is_(None),
                Wallet.is_active.is_(True),
                Asset.code.in_(stablecoins),
            )
        ).all()
        names = dict(
            self.session.execute(select(CatalogNetwork.chain_id, CatalogNetwork.name)).all()
        )
        client = self.fx_client or FrankfurterFxClient(self.settings, self.session)
        # Resultado de la fuente por fecha local, para consultarla una sola vez por fecha.
        source_ok: dict[date, bool] = {}

        missing: list[dict[str, Any]] = []
        for tx, asset_code in rows:
            local_date = to_madrid(as_utc(tx.block_timestamp)).date()
            if has_local_rate(self.session, self.settings, local_date):
                continue
            if local_date not in source_ok:
                source_ok[local_date] = self._source_has_rate(client, local_date)
            if source_ok[local_date]:
                continue
            missing.append(
                {
                    "source_id": tx.id,
                    "local_date": local_date,
                    "chain_id": tx.chain_id,
                    "network": names.get(tx.chain_id),
                    "asset_code": asset_code,
                    "direction": tx.direction,
                    "amount": Decimal(tx.amount),
                }
            )
        missing.sort(key=lambda row: (row["local_date"], row["source_id"]))
        source_errors = sorted(day.isoformat() for day, ok in source_ok.items() if not ok)
        return {"rows": missing, "source_errors": source_errors}

    def missing_rate_movements(self) -> list[dict[str, Any]]:
        """Solo los movimientos sin tipo; ver ``missing_rate_report`` para las fechas fallidas."""
        return self.missing_rate_report()["rows"]

    def _source_has_rate(self, client: RateSource, local_date: date) -> bool:
        """Consulta la fuente para la fecha; ``False`` si no responde o no tiene tipo."""
        try:
            client.get_rate(rate_date=local_date, base="EUR", quote="USD")
        except ExternalError:
            return False
        return True

    def save_rate(self, rate_date: date, rate: Decimal | str) -> dict[str, Any]:
        """Guarda el tipo EUR/USD manual de la fecha; rechaza duplicados y tipos no válidos."""
        row = save_manual_rate(self.session, rate_date, rate)
        return {
            "date": row.rate_date,
            "rate": row.rate,
            "source": row.source,
            "provider": row.provider,
        }
