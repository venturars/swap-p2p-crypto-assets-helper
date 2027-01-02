"""Esquemas Pydantic v2 con Decimal y validación de fechas e importes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
)

from crypto_manager.models.types import as_utc

Direction = Literal["incoming", "outgoing"]


class OperationType(StrEnum):
    """Tipos de operación reconocidos, independientes del activo concreto."""

    BUY_CRYPTO_EUR = "buy_crypto_eur"
    SELL_CRYPTO_EUR = "sell_crypto_eur"
    BUY_CRYPTO_CASH = "buy_crypto_cash"
    SELL_CRYPTO_CASH = "sell_crypto_cash"
    INTERNAL_TRANSFER_WALLET = "internal_transfer_wallet"
    INTERNAL_TRANSFER_NETWORK = "internal_transfer_network"
    OTHER = "other"


def _no_float(value: object, field_name: str) -> object:
    if isinstance(value, float):
        raise ValueError(f"{field_name}: no se admiten floats; use Decimal o cadena")
    return value


def _positive_decimal(value: Decimal | None, field_name: str) -> Decimal | None:
    if value is not None and value <= 0:
        raise ValueError(f"{field_name} debe ser mayor que 0")
    return value


def _non_negative_decimal(value: Decimal | None, field_name: str) -> Decimal | None:
    if value is not None and value < 0:
        raise ValueError(f"{field_name} no puede ser negativo")
    return value


def _check_scale(value: Decimal | None, places: int, field_name: str) -> Decimal | None:
    """Rechaza decimales con más cifras que la columna Numeric destino.

    SQLite no impone precisión ni escala: sin esta comprobación, un valor con más decimales se
    guarda crudo y se lee redondeado, o puede romper un CHECK al volver a cargarlo.
    """
    if value is None:
        return None
    if not value.is_finite():
        raise ValueError(f"{field_name} debe ser un número finito")
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -places:
        raise ValueError(f"{field_name} admite como máximo {places} decimales")
    return value


def _utc_datetime(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return as_utc(value)


class OperationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_type: OperationType
    status: str = Field(default="pending", max_length=32)
    occurred_at: datetime
    eur_amount: Decimal | None = None
    crypto_amount: Decimal | None = None
    asset_id: int | None = None
    exchange_rate: Decimal | None = None
    fee_eur: Decimal | None = None
    fee_crypto: Decimal | None = None
    commission_pct: Decimal | None = None
    counterparty_id: int | None = None
    tax_classification: str = Field(default="unclassified", max_length=64)
    tax_notes: str | None = None
    description: str | None = None
    notes: str | None = None

    @field_validator(
        "eur_amount",
        "crypto_amount",
        "exchange_rate",
        "fee_eur",
        "fee_crypto",
        "commission_pct",
        mode="before",
    )
    @classmethod
    def reject_floats(cls, value: object, info: object) -> object:
        return _no_float(value, getattr(info, "field_name", "importe"))

    @field_validator("eur_amount", "crypto_amount", "exchange_rate")
    @classmethod
    def check_positive(cls, value: Decimal | None, info: object) -> Decimal | None:
        name = getattr(info, "field_name", "importe")
        places = 10 if name == "exchange_rate" else (64 if name == "crypto_amount" else 2)
        _check_scale(value, places, name)
        return _positive_decimal(value, name)

    @field_validator("fee_eur", "fee_crypto")
    @classmethod
    def check_non_negative(cls, value: Decimal | None, info: object) -> Decimal | None:
        name = getattr(info, "field_name", "comisión")
        _check_scale(value, 2 if name == "fee_eur" else 64, name)
        return _non_negative_decimal(value, name)

    @field_validator("commission_pct")
    @classmethod
    def check_commission_pct(cls, value: Decimal | None) -> Decimal | None:
        _check_scale(value, 6, "commission_pct")
        if value is not None and not (Decimal(0) <= value < Decimal(1)):
            raise ValueError("commission_pct debe estar en [0, 1)")
        return value

    @field_validator("occurred_at")
    @classmethod
    def check_occurred_at(cls, value: datetime) -> datetime:
        normalized = _utc_datetime(value)
        assert normalized is not None
        return normalized


class OperationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_type: OperationType | None = None
    status: str | None = Field(default=None, max_length=32)
    occurred_at: datetime | None = None
    eur_amount: Decimal | None = None
    crypto_amount: Decimal | None = None
    asset_id: int | None = None
    exchange_rate: Decimal | None = None
    fee_eur: Decimal | None = None
    fee_crypto: Decimal | None = None
    commission_pct: Decimal | None = None
    counterparty_id: int | None = None
    tax_classification: str | None = Field(default=None, max_length=64)
    tax_notes: str | None = None
    description: str | None = None
    notes: str | None = None

    @field_validator(
        "eur_amount",
        "crypto_amount",
        "exchange_rate",
        "fee_eur",
        "fee_crypto",
        "commission_pct",
        mode="before",
    )
    @classmethod
    def reject_floats(cls, value: object, info: object) -> object:
        return _no_float(value, getattr(info, "field_name", "importe"))

    @field_validator("eur_amount", "crypto_amount", "exchange_rate")
    @classmethod
    def check_positive(cls, value: Decimal | None, info: object) -> Decimal | None:
        name = getattr(info, "field_name", "importe")
        places = 10 if name == "exchange_rate" else (64 if name == "crypto_amount" else 2)
        _check_scale(value, places, name)
        return _positive_decimal(value, name)

    @field_validator("fee_eur", "fee_crypto")
    @classmethod
    def check_non_negative(cls, value: Decimal | None, info: object) -> Decimal | None:
        name = getattr(info, "field_name", "comisión")
        _check_scale(value, 2 if name == "fee_eur" else 64, name)
        return _non_negative_decimal(value, name)

    @field_validator("commission_pct")
    @classmethod
    def check_commission_pct(cls, value: Decimal | None) -> Decimal | None:
        _check_scale(value, 6, "commission_pct")
        if value is not None and not (Decimal(0) <= value < Decimal(1)):
            raise ValueError("commission_pct debe estar en [0, 1)")
        return value

    @field_validator("occurred_at")
    @classmethod
    def check_occurred_at(cls, value: datetime | None) -> datetime | None:
        return _utc_datetime(value)


class CashMovementCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurred_at: datetime
    amount_eur: Decimal
    direction: Direction
    counterparty_reference: str | None = Field(default=None, max_length=255)
    operation_id: str | None = None
    description: str | None = None
    document_id: str | None = None

    @field_validator("amount_eur", mode="before")
    @classmethod
    def reject_floats(cls, value: object) -> object:
        return _no_float(value, "amount_eur")

    @field_validator("amount_eur")
    @classmethod
    def check_amount(cls, value: Decimal) -> Decimal:
        _check_scale(value, 2, "amount_eur")
        checked = _positive_decimal(value, "amount_eur")
        assert checked is not None
        return checked

    @field_validator("occurred_at")
    @classmethod
    def check_occurred_at(cls, value: datetime) -> datetime:
        normalized = _utc_datetime(value)
        assert normalized is not None
        return normalized


class CashMovementUpdate(BaseModel):
    """Corrección de un movimiento de efectivo: los campos obligatorios no pueden quedar vacíos.

    Un campo omitido se conserva; uno informado con ``None`` se rechaza en fecha, importe y
    sentido, y en los campos de texto vacía su valor.
    """

    model_config = ConfigDict(extra="forbid")

    occurred_at: datetime | None = None
    amount_eur: Decimal | None = None
    direction: Direction | None = None
    counterparty_reference: str | None = Field(default=None, max_length=255)
    operation_id: str | None = None
    description: str | None = None
    document_id: str | None = None

    @field_validator("amount_eur", mode="before")
    @classmethod
    def reject_floats(cls, value: object) -> object:
        return _no_float(value, "amount_eur")

    @field_validator("amount_eur")
    @classmethod
    def check_amount(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            raise ValueError("amount_eur no puede quedar vacío")
        _check_scale(value, 2, "amount_eur")
        return _positive_decimal(value, "amount_eur")

    @field_validator("occurred_at")
    @classmethod
    def check_occurred_at(cls, value: datetime | None) -> datetime | None:
        if value is None:
            raise ValueError("occurred_at no puede quedar vacío")
        return _utc_datetime(value)

    @field_validator("direction")
    @classmethod
    def check_direction(cls, value: Direction | None) -> Direction | None:
        if value is None:
            raise ValueError("direction no puede quedar vacío")
        return value


class CashMovementFilter(BaseModel):
    """Criterios opcionales de la lista de movimientos de efectivo.

    Sin criterios, la lista es completa. ``text`` busca en la referencia de contraparte y la
    descripción; una cadena vacía cuenta como ausencia de criterio.
    El rango de fechas se interpreta en días de la zona de visualización.
    """

    model_config = ConfigDict(extra="forbid")

    direction: Direction | None = None
    text: str | None = None
    date_from: date | None = None
    date_to: date | None = None

    @field_validator("text", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class WalletTransactionFilter(BaseModel):
    """Criterios opcionales de la lista y la búsqueda de transacciones de una cartera.

    Todos son opcionales; sin criterios, la búsqueda devuelve la lista completa. El rango de
    fechas se interpreta en la zona de visualización y el servicio comprueba que no esté
    invertido (``DomainError``).
    """

    model_config = ConfigDict(extra="forbid")

    asset: str | None = None
    chain_id: StrictInt | None = None
    counterparty: str | None = None
    tx_hash: str | None = None
    amount: Decimal | None = None
    date_from: date | None = None
    date_to: date | None = None
    direction: Literal["recibida", "enviada"] | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def reject_floats(cls, value: object) -> object:
        return _no_float(value, "amount")

    @field_validator("amount")
    @classmethod
    def check_amount(cls, value: Decimal | None) -> Decimal | None:
        # Coherente con la columna ExactDecimal(64) de las cantidades cripto.
        _check_scale(value, 64, "amount")
        return _positive_decimal(value, "amount")

    @field_validator("asset", "counterparty", "tx_hash", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class BankTransactionFilter(BaseModel):
    """Criterios opcionales para la lista de movimientos bancarios."""

    model_config = ConfigDict(extra="forbid")

    direction: Direction | None = None
    status: Literal["completed", "pending"] | None = None
    text: str | None = None
    date_from: date | None = None
    date_to: date | None = None
    amount: Decimal | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def reject_floats(cls, value: object) -> object:
        return _no_float(value, "amount")

    @field_validator("amount")
    @classmethod
    def check_amount(cls, value: Decimal | None) -> Decimal | None:
        _check_scale(value, 2, "amount")
        return _positive_decimal(value, "amount")

    @field_validator("text", mode="before")
    @classmethod
    def blank_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value


class WalletToken(BaseModel):
    """Token que una cartera sigue: red y dirección del contrato verificado."""

    model_config = ConfigDict(extra="forbid")

    chain_id: StrictInt
    contract_address: StrictStr


class WalletCreate(BaseModel):
    """Alta de cartera: alias, dirección, redes y tokens seguidos.

    Las reglas de alias, dirección, redes y tokens las valida ``WalletRegistryService``
    con códigos de dominio; aquí solo se rechazan tipos inválidos, como floats.
    """

    model_config = ConfigDict(extra="forbid")

    alias: StrictStr
    address: StrictStr
    chain_ids: list[StrictInt]
    tokens: list[WalletToken] = Field(default_factory=list)


class WalletEdit(BaseModel):
    """Edición de cartera: alias, redes y tokens; la dirección no se modifica."""

    model_config = ConfigDict(extra="forbid")

    alias: StrictStr
    chain_ids: list[StrictInt]
    tokens: list[WalletToken] = Field(default_factory=list)


class NetworkCreate(BaseModel):
    """Alta de red del catálogo: solo tipos; las reglas las valida ``CatalogService``."""

    model_config = ConfigDict(extra="forbid")

    chain_id: StrictInt
    name: StrictStr
    explorer_url: StrictStr
    rpc_url: StrictStr
    sync_start_date: date | None = None

    @field_validator("sync_start_date", mode="before")
    @classmethod
    def strict_start_date(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if type(value) is date:
            return value
        raise ValueError("sync_start_date debe ser una fecha AAAA-MM-DD o vacía")


class TokenCreate(BaseModel):
    """Alta de token del catálogo: solo tipos; las reglas las valida ``CatalogService``."""

    model_config = ConfigDict(extra="forbid")

    chain_id: StrictInt
    contract_address: StrictStr
    symbol: StrictStr
    decimals: StrictInt
    asset_code: StrictStr


LinkSource = Literal["bank", "cash", "chain"]


class LinkLegInput(BaseModel):
    """Movimiento de un enlace: referencia al movimiento completo de origen, sin importe propio."""

    model_config = ConfigDict(extra="forbid")

    source_kind: LinkSource
    source_id: StrictInt


class TransferLinkCreate(BaseModel):
    """Alta o corrección de un enlace: entrada y salida completos y una nota opcional."""

    model_config = ConfigDict(extra="forbid")

    incoming: LinkLegInput
    outgoing: LinkLegInput
    notes: str | None = None


class TransferLinkFilter(BaseModel):
    """Criterios opcionales del listado de enlaces; sin criterios, todos los activos."""

    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    include_inactive: bool = False
