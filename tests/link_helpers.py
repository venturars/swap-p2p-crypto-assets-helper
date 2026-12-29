"""Constructores de datos para las pruebas de enlaces de transferencia, cuentas y resultados.

Crean movimientos de banco, efectivo y blockchain en la base temporal de la fixture ``session``.
Los tipos EUR/USD se fijan con ``instalar_tipos``: ninguna prueba sale a la red.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient
from crypto_manager.models import (
    Asset,
    BankAccount,
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    CatalogToken,
    ExchangeRate,
    Token,
    Wallet,
    WalletNetwork,
)
from crypto_manager.operations.errors import ExternalError
from crypto_manager.operations.schemas import LinkLegInput, TransferLinkCreate

CHAIN_BASE = 8453
_SEQ = count(1)


def mediodia(dia: date) -> datetime:
    """Instante UTC a mediodía del día indicado: su fecha local en Madrid es el mismo día."""
    return datetime(dia.year, dia.month, dia.day, 12, 0, tzinfo=UTC)


def cuenta_banco(session: Session) -> BankAccount:
    cuenta = session.scalars(select(BankAccount).where(BankAccount.provider == "revolut")).first()
    if cuenta is None:
        cuenta = BankAccount(
            provider="revolut",
            external_account_id="revolut-current-eur",
            name="Revolut Current (EUR)",
            currency="EUR",
        )
        session.add(cuenta)
        session.flush()
    return cuenta


def banco(
    session: Session,
    *,
    dia: date,
    importe: str,
    direccion: str,
    estado: str = "completed",
    duplicado: bool = False,
    moneda: str = "EUR",
) -> BankTransaction:
    """Movimiento bancario; el importe se guarda en valor absoluto, como en el extracto."""
    tx = BankTransaction(
        account_id=cuenta_banco(session).id,
        booking_date=dia,
        description="Movimiento de prueba",
        counterparty_name="Contraparte de prueba",
        amount_eur=abs(Decimal(importe)),
        currency=moneda,
        status=estado,
        direction=direccion,
        is_duplicate=duplicado,
        fingerprint=f"test-enlace-{next(_SEQ)}",
    )
    session.add(tx)
    session.flush()
    return tx


def efectivo(session: Session, *, dia: date, importe: str, direccion: str) -> CashMovement:
    mov = CashMovement(
        occurred_at=mediodia(dia),
        amount_eur=Decimal(importe),
        direction=direccion,
        description="Efectivo de prueba",
    )
    session.add(mov)
    session.flush()
    return mov


def cartera(session: Session, *, activa: bool = True) -> Wallet:
    seq = next(_SEQ)
    wallet = Wallet(
        alias=f"Cartera {seq}",
        address="0x" + format(seq, "040x"),
        display_address=f"0x{seq:04x}…",
        is_active=activa,
    )
    session.add(wallet)
    session.flush()
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=CHAIN_BASE))
    session.flush()
    return wallet


def _activo(session: Session, code: str, *, simbolo: str | None = None) -> tuple[Asset, Token]:
    """Activo y token de prueba; ``simbolo`` distinto de USD marca una cripto que no es stablecoin."""
    asset = session.scalars(select(Asset).where(Asset.code == code)).first()
    if asset is None:
        asset = Asset(code=code, name=code, asset_type="crypto", decimals=6)
        session.add(asset)
        session.flush()
        contrato = "0x" + code.lower().encode().hex().ljust(40, "0")[:40]
        session.add(
            Token(
                chain_id=CHAIN_BASE,
                contract_address=contrato,
                original_address=contrato,
                symbol=simbolo or code.split("_")[0],
                decimals=6,
                asset_id=asset.id,
                is_native_issuance=False,
            )
        )
        session.flush()
        if simbolo is not None and simbolo not in {"USDC", "USDT", "DAI"}:
            session.add(
                CatalogToken(
                    chain_id=CHAIN_BASE,
                    contract_address=contrato,
                    symbol=simbolo,
                    decimals=6,
                    asset_code=code,
                    activo=True,
                )
            )
            session.flush()
    token = session.scalars(select(Token).where(Token.asset_id == asset.id)).one()
    return asset, token


def cadena(
    session: Session,
    wallet: Wallet,
    *,
    code: str,
    dia: date,
    importe: str,
    direccion: str,
    estado: str = "confirmed",
    revertida: datetime | None = None,
    simbolo: str | None = None,
) -> BlockchainTransaction:
    asset, token = _activo(session, code, simbolo=simbolo)
    seq = next(_SEQ)
    tx = BlockchainTransaction(
        chain_id=CHAIN_BASE,
        tx_hash="0x" + format(seq, "064x"),
        log_index=seq,
        block_number=1000 + seq,
        block_timestamp=mediodia(dia),
        token_id=token.id,
        asset_id=asset.id,
        wallet_id=wallet.id,
        direction=direccion,
        amount=Decimal(importe),
        confirmation_status=estado,
        reorged_at=revertida,
    )
    session.add(tx)
    session.flush()
    return tx


def cachear_tipo(
    session: Session, dia: date, tipo: str, fuente: str = "frankfurter"
) -> ExchangeRate:
    """Guarda en caché el EUR/USD de una fecha, como lo deja una valoración anterior.

    Los candidatos y la conciliación leen solo la base local: un tipo que existe solo en la
    fuente no cuenta hasta que está en caché o como tipo manual.
    """
    fila = ExchangeRate(
        rate_date=dia,
        base_currency="EUR",
        quote_currency="USD",
        rate=Decimal(tipo),
        source=fuente,
        provider="ecb" if fuente == "frankfurter" else None,
        fetched_at=datetime(2026, 6, 10, tzinfo=UTC),
    )
    session.add(fila)
    session.flush()
    return fila


def movimiento_enlace(fuente: str, identificador: int) -> LinkLegInput:
    """Referencia que apunta al movimiento completo; el importe lo toma el servicio del movimiento."""
    return LinkLegInput(source_kind=fuente, source_id=identificador)  # type: ignore[arg-type]


def enlace(
    *,
    entrada: LinkLegInput,
    salida: LinkLegInput,
    notas: str | None = None,
) -> TransferLinkCreate:
    return TransferLinkCreate(incoming=entrada, outgoing=salida, notes=notas)


FxTabla = dict[Any, tuple[str, date] | None]


@pytest.fixture(name="instalar_tipos")
def fijar_tipos(monkeypatch: pytest.MonkeyPatch) -> Callable[[FxTabla], None]:
    """Sustituye ``FrankfurterFxClient.get_rate`` por una tabla fija, sin red ni caché.

    Clave: fecha pedida, o ``None`` para el tipo vigente sin fecha. Valor: ``(tipo, fecha
    efectiva)``, o ``None`` para simular que la fuente no responde.
    """

    def instalar(tabla: FxTabla) -> None:
        def get_rate(
            self: FrankfurterFxClient,
            rate_date: date | None = None,
            *,
            base: str = "EUR",
            quote: str = "USD",
        ) -> dict[str, Any]:
            entrada = tabla.get(rate_date)
            if entrada is None:
                raise ExternalError("sin tipo en la tabla de prueba")
            tipo, efectiva = entrada
            return {
                "date": efectiva,
                "base": base,
                "quote": quote,
                "rate": Decimal(tipo),
                "source": "frankfurter",
                "provider": "ecb",
                "cached": False,
            }

        monkeypatch.setattr(FrankfurterFxClient, "get_rate", get_rate)

    return instalar


@pytest.fixture(name="sin_red", autouse=True)
def bloquear_red(monkeypatch: pytest.MonkeyPatch) -> None:
    """Cualquier llamada HTTP real de estas pruebas falla de inmediato."""
    import requests

    def bloqueada(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Las pruebas de enlaces no deben salir a la red")

    monkeypatch.setattr(requests.Session, "request", bloqueada)
