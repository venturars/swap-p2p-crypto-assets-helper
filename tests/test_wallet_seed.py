"""Siembra de carteras desde ``.env``: alta inicial, sin duplicar y sin reactivar (RF-14)."""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.blockchain.networks import contracts_for_chain
from crypto_manager.blockchain.wallets import seed_default_wallets
from crypto_manager.config.settings import Settings
from crypto_manager.models import Wallet, WalletNetwork, WalletToken
from crypto_manager.operations.schemas import WalletEdit
from crypto_manager.operations.schemas import WalletToken as WalletTokenIn
from crypto_manager.operations.wallets import WalletRegistryService

BASE = 8453
POLYGON = 137
WALLET_A = "0x1111111111111111111111111111111111111111"
WALLET_B = "0x3333333333333333333333333333333333333333"
CONTRACT_BASE = next(iter(contracts_for_chain(BASE)))
CONTRACT_POLYGON = next(iter(contracts_for_chain(POLYGON)))


def _cfg(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "own_wallet_addresses": f"{WALLET_A},{WALLET_B}",
            "initial_chain_ids": f"{BASE},{POLYGON}",
        }
    )


def _redes(session: Session, wallet_id: int) -> set[int]:
    return {
        r.chain_id
        for r in session.scalars(select(WalletNetwork).where(WalletNetwork.wallet_id == wallet_id))
    }


def _tokens(session: Session, wallet_id: int) -> set[str]:
    return {
        r.token.contract_address
        for r in session.scalars(select(WalletToken).where(WalletToken.wallet_id == wallet_id))
    }


def test_siembra_crea_carteras_con_alias_redes_y_usdc(settings: Settings, session: Session) -> None:
    """RF-14: una cartera activa por dirección, con alias «Cartera N», redes y USDC por red."""
    sembradas = seed_default_wallets(session, _cfg(settings))
    session.commit()

    assert [w.alias for w in sembradas] == ["Cartera 1", "Cartera 2"]
    assert all(w.is_active for w in sembradas)
    primera = sembradas[0]
    assert primera.address == WALLET_A
    assert _redes(session, primera.id) == {BASE, POLYGON}
    assert _tokens(session, primera.id) == {CONTRACT_BASE, CONTRACT_POLYGON}


def test_siembra_crea_usdc_por_red(settings: Settings, session: Session) -> None:
    """RF-14 y RF-16: cada red de la cartera sigue exactamente el USDC verificado de esa red."""
    (cartera, _) = seed_default_wallets(session, _cfg(settings))
    session.commit()

    por_red = {
        r.token.chain_id: r.token.contract_address
        for r in session.scalars(select(WalletToken).where(WalletToken.wallet_id == cartera.id))
    }
    assert por_red == {BASE: CONTRACT_BASE, POLYGON: CONTRACT_POLYGON}


def test_siembra_no_duplica_ni_reactiva_una_cartera_dada_de_baja(
    settings: Settings, session: Session
) -> None:
    """Escenario 7: una dirección de ``.env`` dada de baja no se crea otra vez ni se reactiva,
    y no recupera las redes ni los tokens que la persona quitó."""
    cfg = _cfg(settings)
    (cartera, _) = seed_default_wallets(session, cfg)
    session.commit()
    service = WalletRegistryService(session)
    # La persona quita primero el token de Polygon y después la red, porque una red con
    # tokens seguidos no se puede quitar (RF-08).
    service.edit_wallet(
        cartera.id,
        WalletEdit(
            alias="Cartera 1",
            chain_ids=[BASE, POLYGON],
            tokens=[WalletTokenIn(chain_id=BASE, contract_address=CONTRACT_BASE)],
        ),
    )
    service.edit_wallet(
        cartera.id,
        WalletEdit(
            alias="Solo Base",
            chain_ids=[BASE],
            tokens=[WalletTokenIn(chain_id=BASE, contract_address=CONTRACT_BASE)],
        ),
    )
    session.commit()
    service.deactivate_wallet(cartera.id, confirm=True)
    session.commit()

    sembradas = seed_default_wallets(session, cfg)
    session.commit()

    assert len(session.scalars(select(Wallet)).all()) == 2
    fila = session.get(Wallet, cartera.id)
    assert fila is not None
    assert fila.is_active is False
    assert fila.alias == "Solo Base"
    assert _redes(session, cartera.id) == {BASE}
    assert _tokens(session, cartera.id) == {CONTRACT_BASE}
    assert sembradas[0].id == cartera.id


def test_siembra_repetida_no_crea_filas_nuevas(settings: Settings, session: Session) -> None:
    """RF-14: repetir la siembra con las mismas direcciones no cambia el número de filas."""
    cfg = _cfg(settings)
    seed_default_wallets(session, cfg)
    session.commit()
    antes = (
        len(session.scalars(select(Wallet)).all()),
        len(session.scalars(select(WalletNetwork)).all()),
        len(session.scalars(select(WalletToken)).all()),
    )

    seed_default_wallets(session, cfg)
    session.commit()

    despues = (
        len(session.scalars(select(Wallet)).all()),
        len(session.scalars(select(WalletNetwork)).all()),
        len(session.scalars(select(WalletToken)).all()),
    )
    assert despues == antes


def test_siembra_rechaza_red_fuera_de_catalogo(settings: Settings, session: Session) -> None:
    """La configuración con una red que no está en NETWORKS no siembra nada."""
    cfg = settings.model_copy(update={"own_wallet_addresses": WALLET_A, "initial_chain_ids": "1"})

    with pytest.raises(ValueError, match="chain_id=1"):
        seed_default_wallets(session, cfg)
    assert session.scalars(select(Wallet)).all() == []
