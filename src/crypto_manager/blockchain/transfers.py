"""Decodificación de logs `Transfer` ERC-20 y conversión de importes a Decimal."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

# Topic de Transfer(address,address,uint256) de ERC-20 (keccak256 de la firma).
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

_TOPIC_HEX_LENGTH = 66  # "0x" + 64 caracteres
_UINT256_HEX_LENGTH = 66
_ADDRESS_HEX_CHARS = 40


@dataclass(frozen=True)
class TransferLog:
    """Evento Transfer decodificado, sin interpretar la dirección respecto a las carteras."""

    tx_hash: str
    log_index: int
    block_number: int
    from_address: str
    to_address: str
    raw_amount: int
    raw_payload: dict[str, Any]


def _hex(value: Any) -> str:
    """Normaliza bytes, HexBytes o cadenas a una cadena hexadecimal `0x` en minúsculas."""
    if isinstance(value, (bytes, bytearray)):
        return "0x" + bytes(value).hex()
    text = str(value).strip().lower()
    return text if text.startswith("0x") else "0x" + text


def _to_int(value: Any) -> int:
    """Convierte un entero o una cadena decimal o hexadecimal a int."""
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    return int(text, 16) if text.startswith("0x") else int(text)


def _address_from_topic(topic: str) -> str:
    """Extrae la dirección de 20 bytes de un topic indexado de 32 bytes."""
    if len(topic) != _TOPIC_HEX_LENGTH:
        raise ValueError("Topic de dirección con longitud inválida")
    return "0x" + topic[-_ADDRESS_HEX_CHARS:]


def decode_transfer_log(log: Mapping[str, Any]) -> TransferLog | None:
    """Decodifica un log de eth_getLogs con forma de Transfer ERC-20.

    Devuelve ``None`` si el log no tiene tres topics con ``TRANSFER_TOPIC`` en el primero
    (por ejemplo, ERC-721 con cuatro topics). Lanza ``ValueError`` si la forma es de
    Transfer pero algún campo está mal formado.
    """
    try:
        topics = [_hex(topic) for topic in log["topics"]]
    except (KeyError, TypeError) as exc:
        raise ValueError("Log sin topics") from exc
    if len(topics) != 3 or topics[0] != TRANSFER_TOPIC:
        return None

    try:
        address = _hex(log["address"])
        data = _hex(log["data"])
        tx_hash = _hex(log["transactionHash"])
        block_number = _to_int(log["blockNumber"])
        log_index = _to_int(log["logIndex"])
    except (KeyError, TypeError) as exc:
        raise ValueError("Log Transfer sin campos obligatorios") from exc
    except ValueError as exc:
        raise ValueError("Log Transfer con campos numéricos inválidos") from exc

    if len(topics[1]) != _TOPIC_HEX_LENGTH or len(topics[2]) != _TOPIC_HEX_LENGTH:
        raise ValueError("Log Transfer con topics de dirección inválidos")
    if len(data) < 3 or len(data) > _UINT256_HEX_LENGTH:
        raise ValueError("Log Transfer con data fuera de uint256")
    try:
        raw_amount = int(data, 16)
    except ValueError as exc:
        raise ValueError("Log Transfer con data no hexadecimal") from exc

    return TransferLog(
        tx_hash=tx_hash,
        log_index=log_index,
        block_number=block_number,
        from_address=_address_from_topic(topics[1]),
        to_address=_address_from_topic(topics[2]),
        raw_amount=raw_amount,
        raw_payload={
            "address": address,
            "topics": topics,
            "data": data,
            "blockNumber": hex(block_number),
            "transactionHash": tx_hash,
            "logIndex": hex(log_index),
        },
    )


def amount_from_raw(raw: int, decimals: int) -> Decimal:
    """Convierte unidades enteras a Decimal exacto con los decimales del token.

    Se construye desde texto para que el contexto de precisión de Decimal no redondee
    un uint256.
    """
    if raw < 0 or decimals < 0:
        raise ValueError("raw y decimals no pueden ser negativos")
    return Decimal(f"{raw}E-{decimals}")
