"""Resumen de saldos: banco, efectivo y cripto con el tipo vigente (RF-01, RNF-04, CB-11).

Cubre el escenario 1 de la spec y las partidas sin valor. Los tipos se fijan con
``instalar_tipos``; ninguna prueba sale a la red.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from typing import Any

from link_helpers import (  # noqa: F401 - fixtures autouse y tipos de prueba
    bloquear_red,
    cadena,
    cartera,
    efectivo,
    enlace,
    fijar_tipos,
    mediodia,
    pata,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    ImportBatch,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.account_overview import AccountOverviewService
from crypto_manager.operations.service import WalletService

HOY_TIPO = None  # clave de la tabla de prueba para el tipo vigente sin fecha
CHAIN_POLYGON = 137
CONTRATO_USDC_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"  # catálogo sembrado
_SEQ_TX = count(10_000)
_DIA = datetime(2026, 6, 10, tzinfo=UTC).date()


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


def _usdc_base(session: Session, billetera: Wallet, importe: str) -> None:
    """Entrada de USDC en Base a la cartera indicada."""
    tx = cadena(
        session, billetera, code="USDC_BASE", dia=_DIA, importe=importe, direccion="incoming"
    )
    tx.to_address = billetera.address
    session.flush()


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
    assert len(resumen["wallets"]) == 1
    fila = resumen["wallets"][0]
    detalle = WalletService(session, settings).wallet_summary(fila["id"])
    usdc = next(
        asset
        for network in detalle["by_network"]
        for asset in network["assets"]
        if asset["asset"] == "USDC_BASE"
    )
    assert usdc["saldo"] == Decimal("100")
    assert usdc["eur_value"].quantize(Decimal("0.01")) == Decimal("92.59")
    assert fila["eur_total"] == Decimal("92.59")
    assert fila["complete"] is True
    assert fila["pending_tokens"] == 0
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

    assert len(resumen["wallets"]) == 1
    fila = resumen["wallets"][0]
    assert fila["pending_tokens"] == 1
    assert fila["complete"] is False
    assert fila["eur_total"] == Decimal("0.00")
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
    assert len(resumen["wallets"]) == 1
    fila = resumen["wallets"][0]
    assert fila["pending_tokens"] == 1
    assert fila["complete"] is False
    assert fila["eur_total"] == Decimal("0.00")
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


def _usdc_polygon(session: Session, wallet: Wallet, importe: str, direccion: str) -> None:
    """USDC en Polygon (red 137) de una cartera: activo y token creados como en la importación."""
    asset = session.scalars(select(Asset).where(Asset.code == "USDC_POLYGON")).first()
    if asset is None:
        asset = Asset(code="USDC_POLYGON", name="USDC_POLYGON", asset_type="crypto", decimals=6)
        session.add(asset)
        session.flush()
    token = session.scalars(
        select(Token).where(Token.asset_id == asset.id, Token.chain_id == CHAIN_POLYGON)
    ).first()
    if token is None:
        token = Token(
            chain_id=CHAIN_POLYGON,
            contract_address=CONTRATO_USDC_POLYGON,
            original_address=CONTRATO_USDC_POLYGON,
            symbol="USDC",
            decimals=6,
            asset_id=asset.id,
            is_native_issuance=False,
        )
        session.add(token)
        session.flush()
    if wallet.id not in {n.wallet_id for n in wallet.networks if n.chain_id == CHAIN_POLYGON}:
        session.add(WalletNetwork(wallet_id=wallet.id, chain_id=CHAIN_POLYGON))
        session.flush()
    seq = next(_SEQ_TX)
    session.add(
        BlockchainTransaction(
            chain_id=CHAIN_POLYGON,
            tx_hash="0x" + format(seq, "064x"),
            log_index=seq,
            block_number=1000 + seq,
            block_timestamp=mediodia(_DIA),
            token_id=token.id,
            asset_id=asset.id,
            wallet_id=wallet.id,
            direction=direccion,
            amount=Decimal(importe),
            confirmation_status="confirmed",
            reorged_at=None,
        )
    )
    session.flush()


def _fila(resumen: dict[str, Any], wallet_id: int) -> dict[str, Any]:
    return next(fila for fila in resumen["wallets"] if fila["id"] == wallet_id)


def test_cartera_agrupa_tokens_y_redes_en_una_fila(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-14: USDC en Base y USDC en Polygon forman una sola fila con su total en EUR."""
    instalar_tipos({HOY_TIPO: ("1.08", _DIA)})
    _saldo_banco(session, "0.00")
    billetera = cartera(session)
    _usdc_base(session, billetera, "100")
    _usdc_polygon(session, billetera, "50", "incoming")
    session.commit()

    resumen = _resumen(session, settings)

    assert len(resumen["wallets"]) == 1
    fila = _fila(resumen, billetera.id)
    detalle = WalletService(session, settings).wallet_summary(billetera.id)
    assert {red["chain_id"] for red in detalle["by_network"]} == {8453, CHAIN_POLYGON}
    assert fila["eur_total"] == Decimal("138.89")
    assert resumen["eur_total"] == Decimal("138.89")
    assert resumen["eur_total_complete"] is True


def test_etiqueta_usa_alias_o_direccion_abreviada_si_falta(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-15: sin alias, o con alias en blanco, la etiqueta es 0x1234…cdef; nunca queda vacía."""
    instalar_tipos({})
    _saldo_banco(session, "0.00")
    sin_alias = cartera(session)
    sin_alias.alias = ""
    blanco = cartera(session)
    blanco.alias = "   "
    con_alias = cartera(session)
    con_alias.alias = "Ana"
    for billetera in (sin_alias, blanco, con_alias):
        billetera.display_address = "0x1234567890abcdef"
    session.commit()

    resumen = _resumen(session, settings)

    assert _fila(resumen, sin_alias.id)["label"] == "0x1234…cdef"
    assert _fila(resumen, blanco.id)["label"] == "0x1234…cdef"
    assert _fila(resumen, con_alias.id)["label"] == "Ana"
    assert all(fila["label"] for fila in resumen["wallets"])


def test_token_pendiente_no_inventa_importe_y_cuenta_tokens(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-16: dos tokens sin valor EUR suman dos pendientes; el total solo lleva lo valorado."""
    instalar_tipos({HOY_TIPO: ("1.08", _DIA)})
    _saldo_banco(session, "0.00")
    billetera = cartera(session)
    _usdc_base(session, billetera, "100")
    for code, simbolo in (("TKN_BASE", "TKN"), ("OTRO_BASE", "OTRO")):
        tx = cadena(
            session,
            billetera,
            code=code,
            dia=_DIA,
            importe="5",
            direccion="incoming",
            simbolo=simbolo,
        )
        tx.to_address = billetera.address
    session.commit()

    resumen = _resumen(session, settings)

    fila = _fila(resumen, billetera.id)
    assert fila["pending_tokens"] == 2
    assert fila["complete"] is False
    assert fila["eur_total"] == Decimal("92.59")
    assert resumen["eur_total"] == Decimal("92.59")
    assert resumen["eur_total_complete"] is False


def test_saldo_cero_sin_valor_no_es_pendiente(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-16: un token con saldo cero y sin valor EUR no marca la cartera como incompleta."""
    instalar_tipos({})
    _saldo_banco(session, "0.00")
    billetera = cartera(session)
    entrada = cadena(
        session,
        billetera,
        code="TKN_BASE",
        dia=_DIA,
        importe="5",
        direccion="incoming",
        simbolo="TKN",
    )
    salida = cadena(
        session,
        billetera,
        code="TKN_BASE",
        dia=_DIA,
        importe="5",
        direccion="outgoing",
        simbolo="TKN",
    )
    entrada.to_address = billetera.address
    salida.from_address = billetera.address
    session.commit()

    resumen = _resumen(session, settings)

    fila = _fila(resumen, billetera.id)
    assert fila["pending_tokens"] == 0
    assert fila["complete"] is True
    assert resumen["eur_total_complete"] is True


def test_totales_suman_banco_efectivo_y_carteras(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-17: banco 100 + efectivo 20 + cartera 92,59 = 212,59; con una cartera incompleta, no."""
    instalar_tipos({HOY_TIPO: ("1.08", _DIA)})
    _saldo_banco(session, "100.00")
    efectivo(session, dia=_DIA, importe="20.00", direccion="incoming")
    billetera = cartera(session)
    _usdc_base(session, billetera, "100")
    session.commit()

    completo = _resumen(session, settings)
    assert completo["eur_total"] == Decimal("212.59")
    assert completo["eur_total_complete"] is True

    otra = cartera(session)
    tx = cadena(
        session, otra, code="TKN_BASE", dia=_DIA, importe="5", direccion="incoming", simbolo="TKN"
    )
    tx.to_address = otra.address
    session.commit()

    incompleto = _resumen(session, settings)
    assert _fila(incompleto, billetera.id)["eur_total"] == Decimal("92.59")
    assert incompleto["eur_total"] == Decimal("212.59")
    assert incompleto["eur_total_complete"] is False


def test_cartera_dada_de_baja_no_aparece_ni_suma(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-14: solo las carteras activas tienen fila y entran en el total."""
    instalar_tipos({HOY_TIPO: ("1.08", _DIA)})
    _saldo_banco(session, "0.00")
    baja = cartera(session, activa=False)
    fuera = cadena(session, baja, code="USDC_BASE", dia=_DIA, importe="100", direccion="incoming")
    fuera.to_address = baja.address
    session.commit()

    resumen = _resumen(session, settings)

    assert all(fila["id"] != baja.id for fila in resumen["wallets"])
    assert resumen["wallets"] == []
    assert resumen["eur_total"] == Decimal("0.00")
    assert resumen["eur_total_complete"] is True


def test_enlace_no_cambia_la_fila_de_cartera_y_apunta_a_su_movimiento(
    session: Session, settings: Settings, instalar_tipos: Any
) -> None:
    """RF-18: enlazar una salida de cripto no cambia la fila de la cartera; la pata sigue
    apuntando al movimiento de red concreto."""
    from crypto_manager.operations.transfer_links import TransferLinkService

    instalar_tipos({HOY_TIPO: ("1.08", _DIA)})
    _saldo_banco(session, "0.00")
    billetera = cartera(session)
    _usdc_base(session, billetera, "100")
    salida = cadena(
        session, billetera, code="USDC_BASE", dia=_DIA, importe="40", direccion="outgoing"
    )
    salida.from_address = billetera.address
    entrada = efectivo(session, dia=_DIA, importe="40.00", direccion="incoming")
    session.commit()
    antes = _resumen(session, settings)

    creado = TransferLinkService(session, settings).create_link(
        enlace(
            entrada=pata("cash", entrada.id, "40.00"),
            salida=pata("chain", salida.id, "40"),
            tipo="own_transfer",
            alias=None,
        )
    )
    despues = _resumen(session, settings)

    assert _fila(antes, billetera.id) == _fila(despues, billetera.id)
    assert antes["eur_total"] == despues["eur_total"]
    patas = TransferLinkService(session, settings).get_link(creado["id"])["legs"]
    assert {(p["source_kind"], p["source_id"]) for p in patas} == {
        ("cash", entrada.id),
        ("chain", salida.id),
    }
