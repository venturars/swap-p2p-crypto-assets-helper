"""Sincronización por tokens seguidos y carteras activas (RF-12, RF-16, RF-18, CB-09, CB-10).

Reutiliza ``FakeRpc``, ``_transfer`` y ``_cfg`` de ``test_blockchain_sync``: un RPC en memoria
que registra la dirección de cada consulta. No se consulta ninguna red real.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_blockchain_sync import (
    BASE,
    CONTRACT,
    EXTERNAL,
    NETWORK_BY_CHAIN,
    WALLET_A,
    WALLET_B,
    FakeRpc,
    _cfg,
    _transfer,
)

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.sync import ensure_chain_token, sync_chain
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    Asset,
    BlockchainTransaction,
    CatalogToken,
    SyncHistory,
    Token,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.operations.schemas import WalletEdit
from crypto_manager.operations.schemas import WalletToken as WalletTokenIn
from crypto_manager.operations.service import WalletService
from crypto_manager.operations.wallets import WalletRegistryService

OTHER_CONTRACT = "0x" + "d" * 40
OTHER_LOG = {"address": OTHER_CONTRACT}


class RecordingRpc(FakeRpc):
    """FakeRpc que guarda el contrato de cada consulta de logs."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.addresses: list[str] = []

    def get_logs(
        self,
        *,
        from_block: int,
        to_block: int,
        address: str | None = None,
        topics: list[Any] | None = None,
    ) -> list[dict[str, Any]]:
        if address is not None:
            self.addresses.append(address.lower())
        return super().get_logs(
            from_block=from_block, to_block=to_block, address=address, topics=topics
        )


def _wallet(
    session: Session, address: str, *, activa: bool = True, token: Token | None = None
) -> Wallet:
    """Cartera con red base y, si se indica, el token que sigue."""
    wallet = Wallet(
        alias=f"Cartera {address[-4:]}",
        address=address.lower(),
        display_address=address,
        is_active=activa,
    )
    session.add(wallet)
    session.flush()
    session.add(WalletNetwork(wallet_id=wallet.id, chain_id=BASE))
    if token is not None:
        session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
    session.flush()
    return wallet


def _usdc(session: Session) -> Token:
    """Token USDC verificado de la red base, como lo deja la siembra."""
    return ensure_chain_token(session, BASE, CONTRACT)


def _otro_token(session: Session) -> Token:
    """Un segundo token de la red base con su propio activo."""
    asset = Asset(code="OTRO_BASE", name="Otro Base", asset_type="crypto", decimals=6)
    session.add(asset)
    session.flush()
    token = Token(
        chain_id=BASE,
        contract_address=OTHER_CONTRACT,
        original_address=OTHER_CONTRACT,
        symbol="OTR",
        decimals=6,
        asset_id=asset.id,
        is_native_issuance=False,
    )
    session.add(token)
    # Solo cuentan los tokens activos del catálogo: el segundo token también debe estar en él.
    session.add(
        CatalogToken(
            chain_id=BASE,
            contract_address=OTHER_CONTRACT,
            symbol="OTR",
            decimals=6,
            asset_code="OTRO_BASE",
            activo=True,
        )
    )
    session.flush()
    return token


def _rows(session: Session) -> list[BlockchainTransaction]:
    return list(session.scalars(select(BlockchainTransaction).order_by(BlockchainTransaction.id)))


def _cfg_sync(settings: Settings) -> Settings:
    return _cfg(settings)


def test_sync_chain_solo_lee_tokens_seguidos(settings: Settings, session: Session) -> None:
    """Escenario 6 y RF-12: no se leen tokens que ninguna cartera activa sigue. Un token que
    sigue solo una cartera dada de baja tampoco se lee."""
    usdc = _usdc(session)
    _wallet(session, WALLET_A, token=usdc)
    sin_seguidores = _otro_token(session)
    assert sin_seguidores.contract_address == OTHER_CONTRACT
    dada_de_baja = _wallet(session, WALLET_B, activa=False, token=None)
    session.add(WalletToken(wallet_id=dada_de_baja.id, token_id=usdc.id))
    session.flush()
    rpc = RecordingRpc(latest=100, max_block_range=100)

    result = sync_chain(session, _cfg_sync(settings), rpc, NETWORK_BY_CHAIN[BASE])  # type: ignore[arg-type]

    assert result.status == "completed"
    assert set(rpc.addresses) == {CONTRACT.lower()}
    assert OTHER_CONTRACT not in rpc.addresses


def test_sync_chain_no_guarda_movimientos_de_carteras_que_no_siguen_el_token(
    settings: Settings, session: Session
) -> None:
    """Escenario 6: B tiene la red pero no sigue el token; no recibe filas y A sí."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    b = _wallet(session, WALLET_B, token=None)
    logs = [
        _transfer(EXTERNAL, WALLET_B, 4_000_000, block=60),
        _transfer(EXTERNAL, WALLET_A, 2_000_000, block=70),
        _transfer(WALLET_A, WALLET_B, 1_000_000, block=80),
    ]

    result = sync_chain(
        session,
        _cfg_sync(settings),
        RecordingRpc(logs, latest=100, max_block_range=100),
        NETWORK_BY_CHAIN[BASE],
    )  # type: ignore[arg-type]

    assert result.status == "completed"
    rows = _rows(session)
    assert all(row.wallet_id == a.id for row in rows)
    assert {(row.direction, row.amount) for row in rows} == {
        ("incoming", Decimal("2")),
        ("outgoing", Decimal("1")),
    }
    assert b.id not in {row.wallet_id for row in rows}


def test_sync_chain_actualiza_punto_de_control_de_la_red(
    settings: Settings, session: Session
) -> None:
    """Escenario 6: la red sigue su punto de control habitual al terminar el lote."""
    usdc = _usdc(session)
    _wallet(session, WALLET_A, token=usdc)

    sync_chain(
        session,
        _cfg_sync(settings),
        RecordingRpc(latest=100, max_block_range=100),
        NETWORK_BY_CHAIN[BASE],
    )  # type: ignore[arg-type]

    (fila,) = session.scalars(select(SyncHistory).where(SyncHistory.target == "base")).all()
    assert fila.status == "completed"
    assert fila.end_block == 100
    assert fila.checkpoint["last_completed_block"] == 100


def test_sync_sin_tokens_seguidos_no_llama_al_rpc(settings: Settings, session: Session) -> None:
    """CB-09: una cartera activa con la red y sin tokens no lee nada y no llama al RPC."""
    _wallet(session, WALLET_A, token=None)
    rpc = RecordingRpc(latest=40, max_block_range=100)

    result = sync_chain(session, _cfg_sync(settings), rpc, NETWORK_BY_CHAIN[BASE])  # type: ignore[arg-type]

    assert result.status == "completed"
    assert result.records_inserted == 0
    assert rpc.get_logs_calls == []
    assert rpc.addresses == []


def test_sync_no_clasifica_con_carteras_dadas_de_baja(settings: Settings, session: Session) -> None:
    """CB-10: la cartera dada de baja no es propia para clasificar: el envío de B a A es una
    entrada externa para A."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    _wallet(session, WALLET_B, activa=False, token=usdc)
    logs = [_transfer(WALLET_B, WALLET_A, 3_000_000, block=60)]

    sync_chain(
        session,
        _cfg_sync(settings),
        RecordingRpc(logs, latest=100, max_block_range=100),
        NETWORK_BY_CHAIN[BASE],
    )  # type: ignore[arg-type]

    (fila,) = _rows(session)
    assert fila.wallet_id == a.id
    assert fila.direction == "incoming"
    assert fila.amount == Decimal("3")


def test_sync_chain_reanuda_con_varios_tokens(settings: Settings, session: Session) -> None:
    """RF-12 y riesgo de checkpoint: con dos tokens seguidos, un fallo deja el punto de control
    antes del lote fallido y la siguiente ejecución lee ambos tokens desde ese punto."""
    usdc = _usdc(session)
    otro = _otro_token(session)
    a = _wallet(session, WALLET_A, token=usdc)
    session.add(WalletToken(wallet_id=a.id, token_id=otro.id))
    session.flush()
    logs = [
        _transfer(EXTERNAL, WALLET_A, 1_000_000, block=50),
        {**_transfer(EXTERNAL, WALLET_A, 3_000_000, block=72), **OTHER_LOG},
    ]

    # El inicio es el bloque 48 y los lotes de 10 bloques: 48-57, 58-67 y 68-77. El fallo en
    # 68 deja el punto de control en 67.
    primera = sync_chain(
        session,
        _cfg_sync(settings),
        RecordingRpc(logs, latest=100, max_block_range=10, fail_from=68),
        NETWORK_BY_CHAIN[BASE],  # type: ignore[arg-type]
    )
    assert primera.status == "failed"
    assert primera.end_block == 67

    sana = RecordingRpc(logs, latest=100, max_block_range=10)
    reanudada = sync_chain(session, _cfg_sync(settings), sana, NETWORK_BY_CHAIN[BASE])  # type: ignore[arg-type]

    assert reanudada.status == "completed"
    assert min(sana.get_logs_calls) == 68
    assert 48 not in sana.get_logs_calls
    assert {CONTRACT.lower(), OTHER_CONTRACT} <= set(sana.addresses)
    filas = _rows(session)
    assert len(filas) == 2
    assert {fila.token_id for fila in filas} == {usdc.id, otro.id}
    assert {fila.block_number for fila in filas} == {50, 72}


def test_sync_wallet_respeta_tokens_y_red_de_la_cartera(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RF-13: la sincronización de una cartera usa la red y lee solo los tokens seguidos."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    _otro_token(session)
    rpc = RecordingRpc(latest=100, max_block_range=100)
    monkeypatch.setattr(rpc_module, "RpcClient", lambda **_kwargs: rpc)

    (data,) = WalletService(session, _cfg_sync(settings)).sync_wallet(a.id)

    assert data["status"] == "completed"
    assert data["network"] == "base"
    assert set(rpc.addresses) == {CONTRACT.lower()}
    filas = session.scalars(select(SyncHistory).where(SyncHistory.target == "base")).all()
    assert len(filas) == 1


def test_overview_y_saldos_excluyen_carteras_dadas_de_baja(
    settings: Settings, session: Session
) -> None:
    """RF-18 y RF-16: el resumen de la pestaña Wallets y los saldos no muestran la cartera dada
    de baja ni sus transacciones."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    b = _wallet(session, WALLET_B, activa=False, token=usdc)
    for wallet, hash_, amount in ((a, "0x" + "a" * 64, "5"), (b, "0x" + "b" * 64, "7")):
        session.add(
            BlockchainTransaction(
                chain_id=BASE,
                tx_hash=hash_,
                log_index=0,
                block_number=10,
                block_timestamp=datetime(2026, 3, 1, tzinfo=UTC),
                token_id=usdc.id,
                asset_id=usdc.asset_id,
                wallet_id=wallet.id,
                direction="incoming",
                from_address=EXTERNAL,
                to_address=wallet.address,
                amount=Decimal(amount),
                confirmation_status="confirmed",
                confirmations=3,
            )
        )
    session.flush()

    datos = WalletService(session, _cfg_sync(settings)).overview()

    assert [w["label"] for w in datos["wallets"]] == [a.alias]
    assert {m["wallet"] for m in datos["movements"]} == {a.alias}
    saldo_total = sum(b_["amount"] for b_ in datos["balances"])
    assert saldo_total == Decimal("5")


def test_transferencia_con_cartera_dada_de_baja_pasa_a_externa(
    settings: Settings, session: Session
) -> None:
    """CB-10: un envío de la cartera activa a la dada de baja no es interno: la dada de baja
    es contraparte externa en el informe de la activa."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    b = _wallet(session, WALLET_B, activa=False, token=usdc)
    session.add(
        BlockchainTransaction(
            chain_id=BASE,
            tx_hash="0x" + "e" * 64,
            log_index=0,
            block_number=10,
            block_timestamp=datetime(2026, 3, 1, tzinfo=UTC),
            token_id=usdc.id,
            asset_id=usdc.asset_id,
            wallet_id=a.id,
            direction="outgoing",
            from_address=a.address,
            to_address=b.address,
            amount=Decimal("2"),
            confirmation_status="confirmed",
            confirmations=3,
        )
    )
    session.flush()

    movimientos = WalletService(session, _cfg_sync(settings)).wallet_transactions(a.id)

    assert [(m["direction"], m["kind"]) for m in movimientos] == [("enviada", "externa")]
    assert movimientos[0]["to_address"] == b.address


def test_fallo_de_rpc_no_afecta_a_la_edicion_local(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-12: un fallo del RPC deja la sincronización fallida; editar la cartera sigue funcionando."""
    usdc = _usdc(session)
    a = _wallet(session, WALLET_A, token=usdc)
    session.commit()
    fallido = RecordingRpc(latest=100, max_block_range=10, fail_from=48)
    monkeypatch.setattr(rpc_module, "RpcClient", lambda **_kwargs: fallido)

    (data,) = WalletService(session, _cfg_sync(settings)).sync_wallet(a.id)
    assert data["status"] == "failed"

    editada = WalletRegistryService(session).edit_wallet(
        a.id,
        WalletEdit(
            alias="Tras el fallo",
            chain_ids=[BASE],
            tokens=[WalletTokenIn(chain_id=BASE, contract_address=CONTRACT)],
        ),
    )
    session.commit()

    assert editada["alias"] == "Tras el fallo"
