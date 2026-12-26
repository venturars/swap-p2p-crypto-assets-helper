"""Decodificación de logs Transfer ERC-20 y conversión exacta de importes."""

from __future__ import annotations

from decimal import Decimal

import pytest

from crypto_manager.blockchain.transfers import (
    TRANSFER_TOPIC,
    amount_from_raw,
    decode_transfer_log,
)

TOKEN = "0x833589FCD6EDB6E08F4C7C32D4F71B54BDA02913"
FROM_ADDRESS = "0xAbCdEf0000000000000000000000000000001234"
TO_ADDRESS = "0x2222222222222222222222222222222222222222"
TX_HASH = "0x" + "ab" * 32


def _topic_address(address: str) -> str:
    return "0x" + "0" * 24 + address.lower().removeprefix("0x")


def _transfer_log(raw_amount: int = 1_500_000, **overrides: object) -> dict[str, object]:
    log: dict[str, object] = {
        "address": TOKEN,
        "topics": [
            TRANSFER_TOPIC,
            _topic_address(FROM_ADDRESS),
            _topic_address(TO_ADDRESS),
        ],
        "data": "0x" + format(raw_amount, "064x"),
        "blockNumber": 123,
        "transactionHash": TX_HASH,
        "logIndex": 7,
    }
    log.update(overrides)
    return log


def test_decodifica_transfer_con_importe_exacto() -> None:
    """1,5 USDC (1 500 000 unidades) se decodifica a Decimal('1.5') con direcciones en minúsculas."""
    decoded = decode_transfer_log(_transfer_log(1_500_000))

    assert decoded is not None
    assert decoded.raw_amount == 1_500_000
    assert amount_from_raw(decoded.raw_amount, 6) == Decimal("1.5")
    assert isinstance(amount_from_raw(decoded.raw_amount, 6), Decimal)
    assert decoded.from_address == FROM_ADDRESS.lower()
    assert decoded.to_address == TO_ADDRESS
    assert decoded.tx_hash == TX_HASH
    assert decoded.log_index == 7
    assert decoded.block_number == 123
    assert set(decoded.raw_payload) == {
        "address",
        "topics",
        "data",
        "blockNumber",
        "transactionHash",
        "logIndex",
    }
    assert decoded.raw_payload["address"] == TOKEN.lower()
    assert decoded.raw_payload["topics"][0] == TRANSFER_TOPIC


def test_log_con_cuatro_topics_se_omite() -> None:
    """Un log con cuatro topics (forma ERC-721) no es un Transfer ERC-20 y devuelve None."""
    erc721_like = _transfer_log(
        topics=[
            TRANSFER_TOPIC,
            _topic_address(FROM_ADDRESS),
            _topic_address(TO_ADDRESS),
            "0x" + "1" * 64,
        ]
    )
    assert decode_transfer_log(erc721_like) is None


def test_importe_uint256_maximo_sin_redondeo() -> None:
    """El máximo uint256 se convierte con exactitud, sin pasar por float ni por la precisión por defecto."""
    raw = 2**256 - 1
    amount = amount_from_raw(raw, 6)

    assert isinstance(amount, Decimal)
    assert str(amount) == f"{raw // 10**6}.{raw % 10**6:06d}"


def test_transfer_con_campos_mal_formados_lanza_error() -> None:
    """Un log con forma de Transfer pero sin data no se decodifica en silencio."""
    broken = _transfer_log()
    del broken["data"]
    with pytest.raises(ValueError):
        decode_transfer_log(broken)


def test_amount_from_raw_rechaza_negativos() -> None:
    with pytest.raises(ValueError):
        amount_from_raw(-1, 6)
