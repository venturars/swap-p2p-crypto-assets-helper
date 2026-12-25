"""Tipos SQLAlchemy y utilidades de fecha/hora y serialización para auditoría."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from enum import Enum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from decimal import Decimal
from sqlalchemy.types import String, TypeDecorator

MADRID_TZ = ZoneInfo("Europe/Madrid")


def utcnow() -> datetime:
    """Instante actual en UTC con tzinfo aware."""
    return datetime.now(timezone.utc)


def as_utc(dt: datetime) -> datetime:
    """Normaliza un datetime a UTC; naive se interpreta como UTC."""
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_madrid(dt: datetime) -> datetime:
    """Convierte un datetime a Europe/Madrid."""
    return as_utc(dt).astimezone(MADRID_TZ)


def iso_utc(dt: datetime) -> str:
    """ISO-8601 UTC con sufijo Z."""
    return as_utc(dt).isoformat(timespec="microseconds").replace("+00:00", "Z")


class UTCDateTime(TypeDecorator):
    """Guarda ISO-8601 UTC con sufijo Z y devuelve datetime aware UTC."""

    impl = String(40)
    cache_ok = True

    def process_bind_param(self, value: datetime | str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return iso_utc(parsed)
        if not isinstance(value, datetime):
            raise TypeError("UTCDateTime espera un datetime o cadena ISO-8601")
        return iso_utc(value)

    def process_result_value(self, value: str | datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            return as_utc(value)
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return as_utc(parsed)


class ExactDecimal(TypeDecorator):
    """Guarda Decimal como cadena exacta en SQLite, sin pasar por float."""

    impl = String(64)
    cache_ok = True

    def process_bind_param(self, value: Decimal | str | None, dialect: Any) -> str | None:
        if value is None:
            return None
        return format(value if isinstance(value, Decimal) else Decimal(str(value)), "f")

    def process_result_value(self, value: str | Decimal | None, dialect: Any) -> Decimal | None:
        if value is None:
            return None
        return value if isinstance(value, Decimal) else Decimal(str(value))


def json_serializer(obj: Any) -> str:
    """Serializa Decimal, datetime, date, UUID y Enum a cadena para auditoría."""
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return iso_utc(obj)
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, UUID):
        return str(obj)
    if isinstance(obj, Enum):
        return str(obj.value)
    if isinstance(obj, (set, frozenset)):
        return sorted(str(item) for item in obj)
    if isinstance(obj, bytes):
        return obj.hex()
    return str(obj)


def dumps_json(data: Any) -> str:
    """Volcado JSON determinista con el serializador de auditoría."""
    return json.dumps(data, default=json_serializer, ensure_ascii=False, sort_keys=True)
