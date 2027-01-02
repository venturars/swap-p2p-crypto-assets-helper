"""Registro auditado de carteras: alta, edición, baja, bloqueo, puesta a disposición y purga.

Cubre ``WalletRegistryService`` sobre la base SQLite temporal, sin RPC. Las restricciones del
esquema (dirección única, pareja cartera y red única) se comprueban con la base real.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError as SaIntegrityError
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain import rpc as rpc_module
from crypto_manager.blockchain.sync import ensure_chain_token, wallet_sync_target
from crypto_manager.models import (
    AuditLog,
    BlockchainTransaction,
    SyncHistory,
    Token,
    TransferLink,
    TransferLinkLeg,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.models.types import as_utc
from crypto_manager.operations.catalog import CatalogService
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import WalletCreate, WalletEdit
from crypto_manager.operations.schemas import WalletToken as WalletTokenIn
from crypto_manager.operations.service import WalletService
from crypto_manager.operations.wallets import BLOCK_YEARS, WalletRegistryService, block_until

BASE = 8453
POLYGON = 137
ETH = 1
WALLET_A = "0x1111111111111111111111111111111111111111"
MIXED_A = "0xAbCdEf0123456789aBcDeF0123456789ABCDEF01"
WALLET_B = "0x3333333333333333333333333333333333333333"
CONTRACT_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
CONTRACT_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
UNKNOWN_CONTRACT = "0x" + "e" * 40


def _token_in(chain_id: int, contract: str) -> WalletTokenIn:
    return WalletTokenIn(chain_id=chain_id, contract_address=contract)


def _alta(
    service: WalletRegistryService,
    *,
    alias: str = "Principal",
    address: str = WALLET_A,
    chain_ids: list[int] | None = None,
    tokens: list[WalletTokenIn] | None = None,
) -> dict[str, Any]:
    data = WalletCreate(
        alias=alias,
        address=address,
        chain_ids=[BASE] if chain_ids is None else chain_ids,
        tokens=[_token_in(BASE, CONTRACT_BASE)] if tokens is None else tokens,
    )
    return service.register_wallet(data, reason="prueba")


def _audit(session: Session, entity_id: int, action: str | None = None) -> list[AuditLog]:
    stmt = select(AuditLog).where(
        AuditLog.entity_type == "wallet", AuditLog.entity_id == str(entity_id)
    )
    if action is not None:
        stmt = stmt.where(AuditLog.action == action)
    return list(session.scalars(stmt.order_by(AuditLog.id)))


def _wallet_row(session: Session, wallet_id: int) -> Wallet | None:
    session.expire_all()
    return session.get(Wallet, wallet_id)


def _add_transaction(session: Session, wallet: Wallet, tx_hash: str) -> None:
    """Transacción sincronizada de la cartera en la red base con el USDC verificado."""
    token = ensure_chain_token(session, BASE, CONTRACT_BASE)
    session.add(
        BlockchainTransaction(
            chain_id=BASE,
            tx_hash=tx_hash,
            log_index=0,
            block_number=10,
            block_timestamp=datetime(2026, 3, 1, tzinfo=UTC),
            token_id=token.id,
            asset_id=token.asset_id,
            wallet_id=wallet.id,
            direction="outgoing",
            from_address=wallet.address,
            to_address=WALLET_B,
            amount=Decimal("1.5"),
            confirmation_status="confirmed",
            confirmations=5,
        )
    )
    session.flush()


# --- Plazo de bloqueo (RF-18, RF-19) ---------------------------------------------------------


def test_plazo_es_fin_del_sexto_ano_natural() -> None:
    """El bloqueo vence el 31 de diciembre del sexto año natural posterior al del evento."""
    assert BLOCK_YEARS == 6
    assert block_until(datetime(2026, 3, 1, tzinfo=UTC)) == datetime(
        2032, 12, 31, 22, 59, 59, tzinfo=UTC
    )
    # 31 de diciembre a las 23:30 de Madrid sigue siendo el año del evento.
    assert block_until(datetime(2026, 12, 31, 22, 30, tzinfo=UTC)) == datetime(
        2032, 12, 31, 22, 59, 59, tzinfo=UTC
    )


# --- Alta: validación y normalización (RF-02, RF-03, CB-01 a CB-05) --------------------------


def test_alta_guarda_direccion_normalizada_y_checksum(session: Session) -> None:
    """Escenario 1: dirección en minúscula en ``address`` y checksum en ``display_address``."""
    service = WalletRegistryService(session)
    creada = _alta(service, address=f"  {MIXED_A}  ", chain_ids=[BASE])
    session.commit()

    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    assert fila.address == MIXED_A.lower()
    assert fila.display_address == Web3.to_checksum_address(MIXED_A)
    assert fila.is_active is True
    assert creada["address"] == MIXED_A.lower()
    assert [w["id"] for w in service.list_wallets()] == [creada["id"]]

    (alta,) = _audit(session, creada["id"], "create")
    assert alta.before_json is None
    assert alta.after_json["address"] == MIXED_A.lower()
    assert alta.after_json["is_active"] is True


def test_alta_registra_redes_y_token_seguido(session: Session) -> None:
    """La cartera guarda su red y el token verificado que sigue en esa red (RF-01)."""
    service = WalletRegistryService(session)
    creada = _alta(service, chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)])
    session.commit()

    assert creada["networks"] == [{"chain_id": BASE, "name": "base"}]
    assert creada["tokens"][0]["asset_code"] == "USDC_BASE"
    assert session.scalars(
        select(WalletNetwork).where(WalletNetwork.wallet_id == creada["id"])
    ).all()
    assert session.scalars(select(WalletToken).where(WalletToken.wallet_id == creada["id"])).all()


@pytest.mark.parametrize(
    "direccion",
    [
        "",
        "   ",
        "0x123",
        "0x" + "g" * 40,
        "1x" + "a" * 40,
        "0x" + "a" * 41,
        "0x" + "a" * 39,
    ],
)
def test_alta_rechaza_direccion_no_valida(session: Session, direccion: str) -> None:
    """Escenario 2 y CB-02: formato incorrecto se rechaza y no crea filas."""
    service = WalletRegistryService(session)

    with pytest.raises(DomainError) as exc:
        _alta(service, address=direccion)

    assert exc.value.code == "DIRECCION_NO_VALIDA"
    assert session.scalars(select(Wallet)).all() == []
    assert session.scalars(select(AuditLog)).all() == []


def test_alta_rechaza_direccion_nula_en_el_esquema() -> None:
    """CB-02: una dirección nula no llega al servicio: el esquema la rechaza."""
    with pytest.raises(ValidationError):
        WalletCreate(alias="Nula", address=None, chain_ids=[BASE])  # type: ignore[arg-type]


def test_alta_rechaza_direccion_duplicada_en_cualquier_estado(session: Session) -> None:
    """Escenario 2 y CB-03: duplicada activa o dada de baja, en otra forma de escritura.

    El mensaje abrevia la dirección y no revela el alias de la otra cartera.
    """
    service = WalletRegistryService(session)
    original = _alta(service, alias="Secreta", address=MIXED_A)
    session.commit()

    with pytest.raises(DomainError) as activa:
        _alta(service, alias="Otra", address=MIXED_A.lower())
    assert activa.value.code == "DIRECCION_DUPLICADA"
    assert MIXED_A not in str(activa.value)
    assert "Secreta" not in str(activa.value)
    assert MIXED_A.lower()[:6] in str(activa.value)

    service.deactivate_wallet(original["id"], confirm=True)
    session.commit()
    with pytest.raises(DomainError) as inactiva:
        _alta(service, alias="Otra", address=MIXED_A.upper().replace("0X", "0x"))
    assert inactiva.value.code == "DIRECCION_DUPLICADA"
    assert len(session.scalars(select(Wallet)).all()) == 1


def test_direccion_dada_de_baja_no_se_reactiva_con_el_alta(session: Session) -> None:
    """CB-11: volver a dar de alta una dirección dada de baja falla y deja la cartera inactiva."""
    service = WalletRegistryService(session)
    original = _alta(service)
    service.deactivate_wallet(original["id"], confirm=True)
    session.commit()

    with pytest.raises(DomainError) as exc:
        _alta(service)

    assert exc.value.code == "DIRECCION_DUPLICADA"
    assert _wallet_row(session, original["id"]).is_active is False  # type: ignore[union-attr]
    assert service.list_wallets() == []


@pytest.mark.parametrize("alias", ["", "   ", "x" * 129])
def test_alias_no_valido_se_rechaza(session: Session, alias: str) -> None:
    """CB-01: alias vacío, solo espacios o de más de 128 caracteres."""
    with pytest.raises(DomainError) as exc:
        _alta(WalletRegistryService(session), alias=alias)

    assert exc.value.code == "ALIAS_NO_VALIDO"
    assert session.scalars(select(Wallet)).all() == []


def test_alias_de_128_caracteres_se_acepta_recortado(session: Session) -> None:
    """RF-02: el alias se recorta de espacios y admite hasta 128 caracteres."""
    creada = _alta(WalletRegistryService(session), alias="  " + "a" * 128 + "  ")

    assert creada["alias"] == "a" * 128


def test_alta_sin_redes_o_con_red_no_soportada(session: Session) -> None:
    """CB-04: sin redes se rechaza; una red fuera del catálogo, con su código propio."""
    service = WalletRegistryService(session)

    with pytest.raises(DomainError) as sin_redes:
        _alta(service, chain_ids=[], tokens=[])
    assert sin_redes.value.code == "RED_OBLIGATORIA"

    with pytest.raises(DomainError) as no_soportada:
        _alta(service, chain_ids=[ETH], tokens=[])
    assert no_soportada.value.code == "RED_NO_SOPORTADA"
    assert session.scalars(select(Wallet)).all() == []


def test_alta_rechaza_token_fuera_de_red_o_de_catalogo(session: Session) -> None:
    """Escenario 3 y CB-05: token de Polygon con la red Base, o contrato fuera del catálogo."""
    service = WalletRegistryService(session)

    with pytest.raises(DomainError) as fuera_de_red:
        _alta(
            service,
            chain_ids=[BASE],
            tokens=[_token_in(POLYGON, CONTRACT_POLYGON)],
        )
    assert fuera_de_red.value.code == "TOKEN_FUERA_DE_RED"

    with pytest.raises(DomainError) as no_registrado:
        _alta(service, chain_ids=[BASE], tokens=[_token_in(BASE, UNKNOWN_CONTRACT)])
    assert no_registrado.value.code == "TOKEN_NO_REGISTRADO"
    assert session.scalars(select(Wallet)).all() == []


def test_list_catalog_no_crea_filas_y_solo_muestra_redes_soportadas(session: Session) -> None:
    """RF-05: el catálogo sale del catálogo sembrado, sin crear tokens ni activos."""
    antes = len(session.scalars(select(Token)).all())

    catalogo = WalletRegistryService(session).list_catalog()

    assert {n["name"] for n in catalogo["networks"]} == {"base", "polygon"}
    assert {t["chain_id"] for t in catalogo["tokens"]} == {BASE, POLYGON}
    assert all(t["contract_address"].startswith("0x") for t in catalogo["tokens"])
    assert len(session.scalars(select(Token)).all()) == antes


def test_esquema_de_alta_rechaza_tipos_no_enteros() -> None:
    """Los esquemas no aceptan floats ni campos ajenos."""
    with pytest.raises(ValidationError):
        WalletCreate(alias="Flotante", address=WALLET_A, chain_ids=[8453.0])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        WalletCreate(alias="Extra", address=WALLET_A, chain_ids=[BASE], campo="x")  # type: ignore[call-arg]


# --- Restricciones del esquema (RF-04) -------------------------------------------------------


def test_constraint_unica_wallet_address(session: Session) -> None:
    """RF-04: la dirección es única entre todas las carteras, aunque la red cambie."""
    service = WalletRegistryService(session)
    _alta(service, chain_ids=[BASE], tokens=[])
    session.commit()

    session.add(
        Wallet(alias="Repetida", address=WALLET_A, display_address=WALLET_A, is_active=True)
    )
    with pytest.raises(SaIntegrityError):
        session.flush()
    session.rollback()


def test_constraint_unica_wallet_network(session: Session) -> None:
    """RF-04: la pareja (cartera, red) es única en wallet_networks."""
    creada = _alta(WalletRegistryService(session), chain_ids=[BASE], tokens=[])
    session.commit()

    session.add(WalletNetwork(wallet_id=creada["id"], chain_id=BASE))
    with pytest.raises(SaIntegrityError):
        session.flush()
    session.rollback()


def test_constraint_direccion_en_minuscula(session: Session) -> None:
    """RF-03: el esquema guarda la dirección solo en minúscula."""
    session.add(Wallet(alias="Mayus", address=MIXED_A, display_address=MIXED_A, is_active=True))
    with pytest.raises(SaIntegrityError):
        session.flush()
    session.rollback()


# --- Edición (RF-07, RF-08, RF-09, RF-19, CB-06) ---------------------------------------------


def test_edicion_persiste_sin_llamar_al_rpc(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 4 y RNF-01: la edición cambia alias, redes y tokens sin consultar la red."""

    class RpcProhibido:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            raise AssertionError("La edición no puede abrir el RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", RpcProhibido)
    service = WalletRegistryService(session)
    creada = _alta(
        service, alias="Antigua", chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)]
    )
    session.commit()

    editada = service.edit_wallet(
        creada["id"],
        WalletEdit(
            alias="Nueva",
            chain_ids=[BASE, POLYGON],
            tokens=[_token_in(BASE, CONTRACT_BASE), _token_in(POLYGON, CONTRACT_POLYGON)],
        ),
        reason="prueba",
    )
    session.commit()

    assert editada["alias"] == "Nueva"
    assert {n["chain_id"] for n in editada["networks"]} == {BASE, POLYGON}
    assert {t["asset_code"] for t in editada["tokens"]} == {"USDC_BASE", "USDC_POLYGON"}
    fila = _wallet_row(session, creada["id"])
    assert fila is not None and fila.address == WALLET_A
    (update,) = _audit(session, creada["id"], "update")
    assert update.before_json["alias"] == "Antigua"
    assert update.after_json["alias"] == "Nueva"
    assert update.before_json["networks"] == [BASE]
    assert sorted(update.after_json["networks"]) == sorted([BASE, POLYGON])


def test_edicion_no_cambia_la_direccion(session: Session) -> None:
    """RF-07: la dirección no se modifica en la edición; el esquema de edición no la admite."""
    assert "address" not in WalletEdit.model_fields
    with pytest.raises(ValidationError):
        WalletEdit(alias="X", chain_ids=[BASE], address=WALLET_B)  # type: ignore[call-arg]


def test_edicion_rechaza_quitar_red_con_tokens(session: Session) -> None:
    """Escenario 4 y CB-06: quitar la red Base con el token de Base seguido se rechaza."""
    service = WalletRegistryService(session)
    creada = _alta(service, chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)])
    session.commit()

    with pytest.raises(DomainError) as exc:
        service.edit_wallet(
            creada["id"],
            WalletEdit(alias="Principal", chain_ids=[POLYGON], tokens=[]),
        )
    session.rollback()

    assert exc.value.code == "RED_CON_TOKENS_SEGUIDOS"
    fila = _wallet_row(session, creada["id"])
    assert [n.chain_id for n in fila.networks] == [BASE]  # type: ignore[union-attr]
    assert [t.token.chain_id for t in fila.tokens] == [BASE]  # type: ignore[union-attr]
    assert _audit(session, creada["id"], "update") == []


def test_edicion_permite_quitar_red_sin_tokens(session: Session) -> None:
    """RF-08: una red sin tokens seguidos se puede quitar."""
    service = WalletRegistryService(session)
    creada = _alta(service, chain_ids=[BASE, POLYGON], tokens=[])
    session.commit()

    editada = service.edit_wallet(
        creada["id"], WalletEdit(alias="Principal", chain_ids=[BASE], tokens=[])
    )
    session.commit()

    assert [n["chain_id"] for n in editada["networks"]] == [BASE]


def test_edicion_bloquea_valor_anterior(session: Session) -> None:
    """Escenario 11 y RF-19: el alias anterior queda bloqueado hasta el plazo y no se lista."""
    service = WalletRegistryService(session)
    creada = _alta(service, alias="Antiguo nombre")
    session.commit()

    service.edit_wallet(
        creada["id"],
        WalletEdit(alias="Nombre nuevo", chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)]),
    )
    session.commit()

    (update,) = _audit(session, creada["id"], "update")
    assert update.blocked_until is not None
    assert as_utc(update.blocked_until) == block_until(as_utc(update.created_at))
    assert update.before_json["alias"] == "Antiguo nombre"
    vistos = [w["alias"] for w in service.list_wallets()]
    assert vistos == ["Nombre nuevo"]
    assert "Antiguo nombre" not in str(service.list_wallets())


def test_cartera_inexistente_o_inactiva_no_encontrada(session: Session) -> None:
    """CB-08: editar, leer o dar de baja una cartera inexistente o inactiva da no encontrada."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    session.commit()
    service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    for operacion in (
        lambda: service.get_wallet(999_999),
        lambda: service.get_wallet(creada["id"]),
        lambda: service.edit_wallet(
            creada["id"], WalletEdit(alias="X", chain_ids=[BASE], tokens=[])
        ),
        lambda: service.deactivate_wallet(creada["id"], confirm=True),
    ):
        with pytest.raises(NotFoundError) as exc:
            operacion()
        assert exc.value.code == "CARTERA_NO_ENCONTRADA"


# --- Baja (RF-10, CB-07) ---------------------------------------------------------------------


def test_baja_exige_confirmacion(session: Session) -> None:
    """Escenario 5 y CB-07: sin confirmación no cambia nada."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    session.commit()

    with pytest.raises(DomainError) as exc:
        service.deactivate_wallet(creada["id"])
    session.rollback()

    assert exc.value.code == "CONFIRMACION_REQUERIDA"
    fila = _wallet_row(session, creada["id"])
    assert fila is not None and fila.is_active is True
    assert fila.deactivated_at is None
    assert _audit(session, creada["id"], "deactivate") == []


def test_baja_conserva_transacciones_y_audita(session: Session) -> None:
    """Escenario 5: con confirmación la cartera queda inactiva con fecha de baja; redes,
    tokens y transacciones se conservan; sale de las listas y queda registro ``deactivate``."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    _add_transaction(session, fila, "0x" + "a" * 64)
    session.commit()

    resultado = service.deactivate_wallet(creada["id"], confirm=True, reason="prueba")
    session.commit()

    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    assert fila.is_active is False
    assert fila.deactivated_at is not None
    assert resultado["is_active"] is False
    assert len(fila.networks) == 1
    assert len(fila.tokens) == 1
    assert len(session.scalars(select(BlockchainTransaction)).all()) == 1
    assert service.list_wallets() == []
    (baja,) = _audit(session, creada["id"], "deactivate")
    assert baja.before_json["is_active"] is True
    assert baja.after_json["is_active"] is False


def test_baja_bloquea_auditoria_y_cartera(session: Session) -> None:
    """Escenario 10 y RF-18: la cartera y todas sus filas de auditoría quedan bloqueadas."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    session.commit()
    service.edit_wallet(
        creada["id"],
        WalletEdit(alias="Editada", chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)]),
    )
    session.commit()
    resultado = service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    assert fila.blocked_until is not None
    assert as_utc(fila.blocked_until) == resultado["blocked_until"]
    assert as_utc(fila.blocked_until) == block_until(as_utc(fila.deactivated_at))
    filas = _audit(session, creada["id"])
    assert {f.action for f in filas} == {"create", "update", "deactivate"}
    assert all(f.blocked_until is not None for f in filas)


# --- Puesta a disposición (RF-20) ------------------------------------------------------------


def test_disposicion_exige_autoridad_y_audita(session: Session) -> None:
    """Escenario 11 y RF-20: sin autoridad se rechaza; con autoridad devuelve lo bloqueado y
    deja un registro ``disposicion``."""
    service = WalletRegistryService(session)
    creada = _alta(service, alias="Bloqueada")
    session.commit()
    service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    for vacia in ("", "   "):
        with pytest.raises(DomainError) as exc:
            service.blocked_records_for_authorities(vacia)
        assert exc.value.code == "AUTORIDAD_REQUERIDA"
    session.rollback()
    assert session.scalars(select(AuditLog).where(AuditLog.action == "disposicion")).all() == []

    resultado = service.blocked_records_for_authorities("Juzgado de Instrucción nº 1")
    session.commit()

    assert [w["id"] for w in resultado["wallets"]] == [creada["id"]]
    assert {r["action"] for r in resultado["audit_rows"]} == {"create", "deactivate"}
    (registro,) = session.scalars(select(AuditLog).where(AuditLog.action == "disposicion")).all()
    assert registro.reason == "Juzgado de Instrucción nº 1"


def test_disposicion_no_expone_bloqueados_en_listas(session: Session) -> None:
    """RF-20: las listas y lecturas de servicio no devuelven filas bloqueadas."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    session.commit()
    service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    assert service.list_wallets() == []
    with pytest.raises(NotFoundError):
        service.get_wallet(creada["id"])


# --- Purga (RF-21) ---------------------------------------------------------------------------


def test_purga_no_destruye_antes_del_vencimiento(session: Session) -> None:
    """RF-21: la purga solo destruye lo vencido; antes del plazo no toca nada."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    _add_transaction(session, fila, "0x" + "b" * 64)
    service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    antes = datetime.now(UTC) + timedelta(days=1)
    contadores = service.purge_expired_blocks(now=antes)
    session.commit()

    assert contadores["wallets"] == 0
    assert _wallet_row(session, creada["id"]) is not None
    assert len(session.scalars(select(BlockchainTransaction)).all()) == 1


def test_purga_destruye_bloqueados_vencidos(session: Session) -> None:
    """Escenario 10 y RF-21: tras el vencimiento se destruyen la cartera, sus redes, tokens,
    transacciones, sincronizaciones y filas bloqueadas; queda un ``purge`` sin datos personales."""
    service = WalletRegistryService(session)
    creada = _alta(service, alias="Para purgar")
    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    _add_transaction(session, fila, "0x" + "c" * 64)
    session.add(
        SyncHistory(
            source_type="blockchain",
            provider="json-rpc",
            target=wallet_sync_target(creada["id"], BASE),
            start_block=0,
            status="completed",
            started_at=datetime(2026, 3, 1, tzinfo=UTC),
        )
    )
    session.commit()
    resultado = service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    contadores = service.purge_expired_blocks(now=resultado["blocked_until"] + timedelta(days=1))
    session.commit()

    assert contadores["wallets"] == 1
    assert contadores["blockchain_transactions"] == 1
    assert contadores["sync_history"] == 1
    assert contadores["wallet_networks"] == 1
    assert contadores["wallet_tokens"] == 1
    assert session.get(Wallet, creada["id"]) is None
    assert session.scalars(select(BlockchainTransaction)).all() == []
    assert session.scalars(select(WalletNetwork)).all() == []
    assert session.scalars(select(WalletToken)).all() == []
    assert session.scalars(select(SyncHistory)).all() == []
    assert (
        session.scalars(
            select(AuditLog).where(
                AuditLog.entity_id == str(creada["id"]), AuditLog.action != "purge"
            )
        ).all()
        == []
    )

    (purga,) = session.scalars(select(AuditLog).where(AuditLog.action == "purge")).all()
    assert purga.before_json is None
    assert purga.after_json is None
    assert purga.entity_id == str(creada["id"])
    assert WALLET_A not in str(purga.reason or "")
    assert "Para purgar" not in str(purga.reason or "")


def test_purga_con_movimiento_enlazado_da_de_baja_el_enlace(session: Session) -> None:
    """La purga retira las patas de enlace antes de borrar la transacción, sin romper FKs."""
    service = WalletRegistryService(session)
    creada = _alta(service)
    fila = _wallet_row(session, creada["id"])
    assert fila is not None
    _add_transaction(session, fila, "0x" + "d" * 64)
    btc = session.scalars(select(BlockchainTransaction)).one()
    link = TransferLink(link_date=date(2026, 3, 1), notes="", is_active=True)
    session.add(link)
    session.flush()
    session.add(
        TransferLinkLeg(
            link_id=link.id,
            side="outgoing",
            blockchain_transaction_id=btc.id,
            asset_code="USDC_BASE",
            eur_value=Decimal("1.00"),
            fx_rate_eur_usd=Decimal("1.08"),
            fx_rate_date=date(2026, 3, 1),
            fx_source="manual",
        )
    )
    session.commit()
    resultado = service.deactivate_wallet(creada["id"], confirm=True)
    session.commit()

    contadores = service.purge_expired_blocks(now=resultado["blocked_until"] + timedelta(days=1))
    session.commit()

    assert contadores["transfer_link_legs"] == 1
    assert session.scalars(select(TransferLinkLeg)).all() == []
    assert session.get(TransferLink, link.id) is not None
    assert session.get(TransferLink, link.id).is_active is False
    assert session.get(BlockchainTransaction, btc.id) is None
    assert session.get(Wallet, creada["id"]) is None


def test_purga_no_toca_carteras_activas(session: Session) -> None:
    """RF-21: una cartera activa nunca entra en la purga, aunque tenga bloqueos anteriores."""
    service = WalletRegistryService(session)
    activa = _alta(service)
    session.commit()

    contadores = service.purge_expired_blocks(now=datetime.now(UTC) + timedelta(days=10_000))
    session.commit()

    assert contadores["wallets"] == 0
    assert [w["id"] for w in service.list_wallets()] == [activa["id"]]


# --- Atomicidad (RNF-02) ---------------------------------------------------------------------


def test_error_revierte_cartera_y_auditoria(session: Session) -> None:
    """RNF-02: si el alta falla a mitad, el rollback deja la base como estaba."""
    service = WalletRegistryService(session)
    antes_wallets = len(session.scalars(select(Wallet)).all())
    antes_tokens = len(session.scalars(select(Token)).all())

    with pytest.raises(DomainError):
        _alta(
            service,
            tokens=[_token_in(BASE, CONTRACT_BASE), _token_in(BASE, UNKNOWN_CONTRACT)],
        )
    session.rollback()

    assert len(session.scalars(select(Wallet)).all()) == antes_wallets
    assert len(session.scalars(select(Token)).all()) == antes_tokens
    assert session.scalars(select(AuditLog)).all() == []


def test_editar_una_cartera_y_su_auditoria_se_confirman_juntas(session: Session) -> None:
    """RNF-02: edición y auditoría están en la misma transacción: sin commit no hay registro."""
    service = WalletRegistryService(session)
    creada = _alta(service, alias="Original")
    session.commit()
    service.edit_wallet(
        creada["id"],
        WalletEdit(alias="Cambiada", chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)]),
    )
    session.rollback()

    fila = _wallet_row(session, creada["id"])
    assert fila is not None and fila.alias == "Original"
    assert _audit(session, creada["id"], "update") == []


# --- Traducción de la siembra: registro desde la base y redes activas (RF-01 a RF-07, CB-01 a CB-03)


def test_alta_edicion_y_baja_solo_desde_registro(session: Session) -> None:
    """Escenario 2: la base empieza sin carteras y solo el registro las crea, edita y da de baja."""
    assert session.scalars(select(Wallet)).all() == []
    service = WalletRegistryService(session)

    creada = _alta(service, alias="Principal")
    session.commit()
    assert [w.alias for w in session.scalars(select(Wallet)).all()] == ["Principal"]

    service.edit_wallet(
        creada["id"],
        WalletEdit(alias="Editada", chain_ids=[BASE], tokens=[_token_in(BASE, CONTRACT_BASE)]),
        reason="prueba",
    )
    session.commit()
    assert _wallet_row(session, creada["id"]).alias == "Editada"

    service.deactivate_wallet(creada["id"], confirm=True, reason="prueba")
    session.commit()
    row = _wallet_row(session, creada["id"])
    assert row.is_active is False
    assert row.blocked_until is not None
    assert [a.action for a in _audit(session, creada["id"])] == [
        "create",
        "update",
        "deactivate",
    ]


def test_sin_carteras_no_hay_redes_que_sincronizar(
    session: Session, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 5 y CB-01: base sin carteras, sin redes que sincronizar y sin llamadas RPC."""

    def _sin_rpc(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("Sin carteras no debe llamarse al RPC")

    monkeypatch.setattr(rpc_module, "RpcClient", _sin_rpc)
    servicio = WalletService(session, settings)

    assert servicio.active_chain_ids() == []
    assert servicio.sync_all() == []
    assert servicio.overview()["sync"] == []
    assert session.scalars(select(Wallet)).all() == []


def test_active_chain_ids_solo_redes_de_carteras_activas(session: Session, settings: Any) -> None:
    """Escenario 6: redes distintas de las carteras activas, sin repetidos y ordenadas."""
    servicio = WalletService(session, settings)
    registro = WalletRegistryService(session)
    _alta(registro, alias="A", address=WALLET_A, chain_ids=[BASE])
    session.commit()
    assert servicio.active_chain_ids() == [BASE]

    _alta(registro, alias="B", address=WALLET_B, chain_ids=[POLYGON, BASE], tokens=[])
    session.commit()
    # Orden del diseño: ascendente por chain_id (137 antes que 8453).
    assert servicio.active_chain_ids() == [POLYGON, BASE]


def test_cartera_dada_de_baja_no_aporta_redes(
    session: Session, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Escenario 7 y CB-03: la red de una cartera dada de baja deja de contar y de sincronizarse."""
    registro = WalletRegistryService(session)
    _alta(registro, alias="Activa", address=WALLET_A, chain_ids=[BASE])
    dada_baja = _alta(registro, alias="Baja", address=WALLET_B, chain_ids=[POLYGON], tokens=[])
    session.commit()
    registro.deactivate_wallet(dada_baja["id"], confirm=True, reason="prueba")
    session.commit()

    servicio = WalletService(session, settings)
    assert servicio.active_chain_ids() == [BASE]

    sincronizadas: list[int] = []

    def _registra(self: WalletService, chain_id: int) -> dict[str, Any]:
        sincronizadas.append(chain_id)
        return {"chain_id": chain_id, "status": "completed"}

    monkeypatch.setattr(WalletService, "sync_chain", _registra)
    servicio.sync_all()
    assert sincronizadas == [BASE]
    assert [red["chain_id"] for red in servicio.overview()["sync"]] == [BASE]


def test_direccion_existente_no_se_duplica_ni_reactiva(session: Session, settings: Any) -> None:
    """CB-02 y CB-03: una dirección ya registrada, activa o dada de baja, no crea ni reactiva."""
    registro = WalletRegistryService(session)
    original = _alta(registro, alias="Original", address=WALLET_A, chain_ids=[BASE])
    session.commit()

    with pytest.raises(DomainError) as duplicada:
        _alta(registro, alias="Repetida", address=WALLET_A, chain_ids=[BASE])
    assert duplicada.value.code == "DIRECCION_DUPLICADA"
    session.rollback()

    registro.deactivate_wallet(original["id"], confirm=True, reason="prueba")
    session.commit()
    with pytest.raises(DomainError) as tras_baja:
        _alta(registro, alias="Reactivar", address=WALLET_A, chain_ids=[BASE])
    assert tras_baja.value.code == "DIRECCION_DUPLICADA"
    session.rollback()

    filas = session.scalars(select(Wallet).where(Wallet.address == WALLET_A)).all()
    assert len(filas) == 1
    assert filas[0].is_active is False
    assert filas[0].alias == "Original"


# --- Catálogo: token dado de baja (escenario 9) ----------------------------------------------


def test_token_inactivo_no_admite_altas_de_cartera(session: Session) -> None:
    """Escenario 9: un USDC de Base dado de baja rechaza el alta de la cartera, sin filas."""
    CatalogService(session).deactivate_token(BASE, CONTRACT_BASE, reason="prueba")
    session.commit()
    antes = session.scalar(select(func.count()).select_from(Wallet))

    service = WalletRegistryService(session)
    with pytest.raises(DomainError) as exc:
        _alta(service, tokens=[_token_in(BASE, CONTRACT_BASE)])

    assert exc.value.code == "TOKEN_NO_REGISTRADO"
    assert session.scalar(select(func.count()).select_from(Wallet)) == antes
