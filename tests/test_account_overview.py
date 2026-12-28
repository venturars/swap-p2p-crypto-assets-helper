"""Resumen de saldos: banco, efectivo y cripto con el tipo vigente (RF-01, RNF-04, CB-11).

Cubre el escenario 1 de la spec y las partidas sin valor. Los tipos se fijan con
``instalar_tipos``; ninguna prueba sale a la red.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    bloquear_red,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    pata,
)
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import BlockchainTransaction, ImportBatch
from crypto_manager.operations.account_overview import AccountOverviewService

HOY_TIPO = None  # clave de la tabla de prueba para el tipo vigente sin fecha


def _saldo_banco(session: Session, importe: str) -> None:
    """Último saldo AIS informado por el lote bancario, como en la importación real."""
    ahora = datetime(2026, 6, 10, 12, tzinfo=UTC)
    session.add(
        ImportBatch(
            source_type="bank",
            provider="revolut",
            started_at=ahora,
            finished_at=ahora,
            summary_json={"eur_balance": importe},
        )
    )
    session.flush()


def _usdc_recibidos(session: Session, importe: str) -> BlockchainTransaction:
    """Entrada confirmada a una cartera propia activa, de USDC en USDC_BASE."""
    billetera = cartera(session)
    tx = cadena(
        session,
        billetera,
        code="USDC_BASE",
        dia=datetime(2026, 6, 10, tzinfo=UTC).date(),
        importe=importe,
        direccion="incoming",
    )
    tx.to_address = billetera.address
    session.flush()
    return tx


def _resumen(session: Session, settings: Settings) -> dict[str, Any]:
    return AccountOverviewService(session, settings).summary()


def test_saldos_coinciden_con_dashboard_y_valoran_usdc(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Escenario 1: banco 1200, efectivo 300, 100 USDC a 1,08 = 92,59 EUR; total 1592,59."""
    instalar_tipos({HOY_TIPO: ("1.08", datetime(2026, 6, 10, tzinfo=UTC).date())})
    _saldo_banco(session, "1200.00")
    efectivo(
        session,
        dia=datetime(2026, 6, 10, tzinfo=UTC).date(),
        importe="300.00",
        direccion="incoming",
    )
    _usdc_recibidos(session, "100")
    session.commit()

    resumen = _resumen(session, settings)

    assert resumen["eur_bank"] == Decimal("1200.00")
    assert resumen["eur_cash"] == Decimal("300.00")
    usdc = next(row for row in resumen["crypto"] if row["asset_code"] == "USDC_BASE")
    assert usdc["amount"] == Decimal("100")
    assert usdc["eur_value"] == Decimal("92.59")
    assert usdc["network"] == "base"
    assert resumen["eur_total"] == Decimal("1592.59")
    assert resumen["eur_total_complete"] is True
    assert resumen["fx"]["rate"] == Decimal("1.08")
    assert resumen["fx"]["date"] == datetime(2026, 6, 10, tzinfo=UTC).date()
    assert resumen["fx"]["source"] == "frankfurter"


def test_saldo_banco_coincide_con_el_dashboard(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    from crypto_manager.operations.service import AccountingService

    instalar_tipos({})
    _saldo_banco(session, "1234.56")
    session.commit()

    resumen = _resumen(session, settings)

    assert (
        resumen["eur_bank"] == AccountingService(session).dashboard_summary()["eur_revolut_balance"]
    )


def test_cripto_sin_valor_deja_el_total_incompleto(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """Un token que no es stablecoin no tiene valor EUR: el total lo indica."""
    instalar_tipos({HOY_TIPO: ("1.08", datetime(2026, 6, 10, tzinfo=UTC).date())})
    _saldo_banco(session, "100.00")
    billetera = cartera(session)
    tx = cadena(
        session,
        billetera,
        code="TKN_BASE",
        dia=datetime(2026, 6, 10, tzinfo=UTC).date(),
        importe="5",
        direccion="incoming",
        simbolo="TKN",
    )
    tx.to_address = billetera.address
    session.commit()

    resumen = _resumen(session, settings)

    token = next(row for row in resumen["crypto"] if row["asset_code"] == "TKN_BASE")
    assert token["amount"] == Decimal("5")
    assert token["eur_value"] is None
    assert resumen["eur_total"] == Decimal("100.00")
    assert resumen["eur_total_complete"] is False


def test_fuente_caida_deja_stablecoins_sin_valor_y_no_inventa_tipo(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """CB-11: sin tipo vigente, las stablecoins quedan sin valor y no hay tipo que mostrar."""
    instalar_tipos({})
    _saldo_banco(session, "50.00")
    _usdc_recibidos(session, "100")
    session.commit()

    resumen = _resumen(session, settings)

    assert resumen["fx"] is None
    usdc = next(row for row in resumen["crypto"] if row["asset_code"] == "USDC_BASE")
    assert usdc["eur_value"] is None
    assert resumen["eur_total"] == Decimal("50.00")
    assert resumen["eur_total_complete"] is False


def test_enlazar_no_cambia_los_saldos(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-01: los enlaces no alteran ningún saldo; el resumen se lee igual antes y después."""
    from crypto_manager.operations.transfer_links import TransferLinkService

    instalar_tipos({})
    _saldo_banco(session, "1000.00")
    entrada = efectivo(
        session, dia=datetime(2026, 6, 10, tzinfo=UTC).date(), importe="40.00", direccion="incoming"
    )
    salida = efectivo(
        session, dia=datetime(2026, 6, 10, tzinfo=UTC).date(), importe="40.00", direccion="outgoing"
    )
    session.commit()
    antes = _resumen(session, settings)

    TransferLinkService(session, settings).create_link(
        enlace(
            entrada=pata("cash", entrada.id, "40.00"),
            salida=pata("cash", salida.id, "40.00"),
            tipo="own_transfer",
            alias=None,
        )
    )
    despues = _resumen(session, settings)

    assert antes["eur_bank"] == despues["eur_bank"]
    assert antes["eur_cash"] == despues["eur_cash"]
    assert antes["eur_total"] == despues["eur_total"]
