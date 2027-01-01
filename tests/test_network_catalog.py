"""Catálogo de redes y tokens: alta, edición, baja, validación, auditoría, prueba del RPC y cuaderno.

Cubre ``CatalogService`` sobre la base SQLite temporal (con el catálogo sembrado de conftest).
La prueba del RPC se simula con dobles de ``Web3``: ninguna prueba sale a la red.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import NetworkConfig
from crypto_manager.blockchain.wallets import ensure_chain_token
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    BlockchainTransaction,
    CatalogNetwork,
    CatalogToken,
    Wallet,
    WalletToken,
)
from crypto_manager.operations import catalog as catalog_ops
from crypto_manager.operations.catalog import CatalogService
from crypto_manager.operations.errors import ConflictError, DomainError, NotFoundError
from crypto_manager.operations.schemas import NetworkCreate, TokenCreate, WalletCreate
from crypto_manager.operations.schemas import WalletToken as WalletTokenIn
from crypto_manager.operations.service import explorer_tx_url
from crypto_manager.operations.wallets import WalletRegistryService
from crypto_manager.ui import catalog as catalog_ui

BASE = 8453
POLYGON = 137
OPTIMISM = 10
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
USDC_POLYGON = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"
LOWER_ADDRESS = "0xabcdef0123456789abcdef0123456789abcdef01"
SECRET = "SECRETKEY-123"
SECRET_URL = f"https://rpc.example.test/v1/{SECRET}"
WALLET_A = "0x1111111111111111111111111111111111111111"


def _net(**update: Any) -> NetworkCreate:
    values: dict[str, Any] = {
        "chain_id": OPTIMISM,
        "name": "optimism",
        "explorer_url": "https://optimistic.etherscan.io",
        "rpc_url": "https://optimism.drpc.org",
    }
    values.update(update)
    return NetworkCreate(**values)


def _token(**update: Any) -> TokenCreate:
    values: dict[str, Any] = {
        "chain_id": BASE,
        "contract_address": LOWER_ADDRESS,
        "symbol": "TST",
        "decimals": 18,
        "asset_code": "TST_BASE",
    }
    values.update(update)
    return TokenCreate(**values)


def _ts() -> datetime:
    return datetime(2026, 3, 1, tzinfo=UTC)


def _audit(session: Session, entity_type: str, entity_id: str) -> list[AuditLog]:
    stmt = (
        select(AuditLog)
        .where(AuditLog.entity_type == entity_type, AuditLog.entity_id == entity_id)
        .order_by(AuditLog.id)
    )
    return list(session.scalars(stmt))


def _count(session: Session, model: Any) -> int:
    return int(session.scalar(select(func.count()).select_from(model)) or 0)


class FakeWeb3:
    """Doble de ``Web3``: ``eth.chain_id`` devuelve el valor indicado o lanza el error dado."""

    remote_chain: int | None = None
    error: Exception | None = None
    calls = 0

    def __init__(self, provider: object) -> None:
        self.eth = self

    @staticmethod
    def HTTPProvider(url: str, request_kwargs: object = None) -> object:  # noqa: N802
        return object()

    @property
    def chain_id(self) -> int:
        FakeWeb3.calls += 1
        if FakeWeb3.error is not None:
            raise FakeWeb3.error
        assert FakeWeb3.remote_chain is not None
        return FakeWeb3.remote_chain


@pytest.fixture
def fake_web3(monkeypatch: pytest.MonkeyPatch) -> type[FakeWeb3]:
    """Sustituye ``web3.Web3`` por el doble; restaura los valores de clase tras cada prueba."""
    import web3

    monkeypatch.setattr(web3, "Web3", FakeWeb3)
    FakeWeb3.remote_chain = None
    FakeWeb3.error = None
    FakeWeb3.calls = 0
    return FakeWeb3


# --- Escenarios de alta, duplicados, edición y baja -------------------------------------------


def test_alta_red_valida_queda_activa_y_auditada(session: Session) -> None:
    """Escenario 1: la red nueva aparece activa, se devuelve como activa y queda `create`."""
    service = CatalogService(session)
    service.create_network(_net())
    session.commit()

    activas = service.list_catalog()["networks"]
    assert OPTIMISM in {n["chain_id"] for n in activas}
    assert service.network_config(OPTIMISM).name == "optimism"
    (alta,) = _audit(session, "catalog_network", str(OPTIMISM))
    assert alta.action == "create"
    assert alta.before_json is None
    assert alta.after_json is not None and alta.after_json["rpc_url"] == "https://optimism.drpc.org"


def test_alta_token_normaliza_direccion_a_checksum(session: Session) -> None:
    """Escenario 2: la dirección en minúsculas se guarda en EIP-55 y el token queda activo."""
    service = CatalogService(session)
    row = service.create_token(_token())
    session.commit()

    esperada = Web3.to_checksum_address(LOWER_ADDRESS)
    assert row.contract_address == esperada
    tokens = service.list_catalog()["tokens"]
    fila = next(t for t in tokens if t["asset_code"] == "TST_BASE")
    assert fila["contract_address"] == esperada
    assert fila["activo"] is True
    assert isinstance(fila["decimals"], int)
    assert _audit(session, "catalog_token", "TST_BASE")[0].action == "create"


def test_duplicados_de_red_y_token_se_rechazan(session: Session) -> None:
    """Escenario 3: mismo chain_id, mismo nombre o mismo par red-contrato dan conflicto."""
    service = CatalogService(session)
    service.create_token(_token(asset_code="X1"))
    session.commit()
    antes = _count(session, CatalogNetwork), _count(session, CatalogToken)

    with pytest.raises(ConflictError) as red_id:
        service.create_network(_net(chain_id=BASE, name="otra"))
    assert red_id.value.code == "RED_DUPLICADA"
    with pytest.raises(ConflictError) as red_nombre:
        service.create_network(_net(chain_id=OPTIMISM, name="base"))
    assert red_nombre.value.code == "RED_DUPLICADA"
    with pytest.raises(ConflictError) as token_par:
        service.create_token(_token(asset_code="X2"))
    assert token_par.value.code == "TOKEN_DUPLICADO"
    with pytest.raises(ConflictError) as token_activo:
        service.create_token(
            _token(contract_address=USDC_POLYGON.lower(), chain_id=BASE, asset_code="X1")
        )
    assert token_activo.value.code == "ASSET_DUPLICADO"
    with pytest.raises(ConflictError) as asset_sembrado:
        service.create_token(
            _token(contract_address=USDC_POLYGON, chain_id=BASE, asset_code="USDC_BASE")
        )
    assert asset_sembrado.value.code == "ASSET_DUPLICADO"

    assert (_count(session, CatalogNetwork), _count(session, CatalogToken)) == antes


def test_validacion_local_rechaza_formatos_y_rangos(session: Session) -> None:
    """Escenario 4: cada alta inválida se rechaza con su código y no escribe ni audita."""
    service = CatalogService(session)
    antes = _count(session, AuditLog)
    casos: list[tuple[Any, str]] = [
        (lambda: service.create_network(_net(chain_id=0)), "CHAIN_ID_NO_VALIDO"),
        (
            lambda: service.create_network(_net(explorer_url="http://x.example")),
            "EXPLORER_NO_VALIDO",
        ),
        (
            lambda: service.create_network(_net(rpc_url="ftp://optimism.example")),
            "RPC_URL_NO_VALIDA",
        ),
        (lambda: service.create_token(_token(decimals=-1)), "DECIMALS_NO_VALIDOS"),
        (
            lambda: service.create_token(
                _token(contract_address="0xAbCdEf0123456789aBcDeF0123456789ABCDEF01")
            ),
            "DIRECCION_NO_VALIDA",
        ),
    ]
    for accion, codigo in casos:
        with pytest.raises(DomainError) as exc:
            accion()
        assert exc.value.code == codigo

    assert _count(session, AuditLog) == antes
    assert session.scalar(select(CatalogNetwork).where(CatalogNetwork.chain_id == 0)) is None


def test_edicion_de_red_registra_before_y_after_y_valida_nombre(session: Session) -> None:
    """Escenario 5: `name`, `explorer_url` y `rpc_url` cambian con `update`."""
    service = CatalogService(session)
    service.update_network(
        POLYGON,
        {
            "name": "matic",
            "explorer_url": "https://polygonscan.com/",
            "rpc_url": "https://polygon.gateway.tenderly.co/abc123",
        },
    )
    session.commit()

    (cambio,) = _audit(session, "catalog_network", str(POLYGON))
    assert cambio.action == "update"
    assert cambio.before_json is not None and cambio.after_json is not None
    assert cambio.before_json["name"] == "polygon"
    assert cambio.before_json["rpc_url"] == "https://polygon.drpc.org"
    assert cambio.after_json["name"] == "matic"
    assert cambio.after_json["explorer_url"] == "https://polygonscan.com/"
    assert cambio.after_json["rpc_url"] == "https://polygon.gateway.tenderly.co/…"
    assert service.network_config(POLYGON).rpc_url == "https://polygon.gateway.tenderly.co/abc123"
    assert service.network_config(POLYGON).name == "matic"

    antes = _count(session, AuditLog)
    with pytest.raises(ConflictError) as duplicado:
        service.update_network(POLYGON, {"name": "base"})
    assert duplicado.value.code == "RED_DUPLICADA"
    with pytest.raises(DomainError) as no_editable:
        service.update_network(POLYGON, {"chain_id": 10})
    assert no_editable.value.code == "CAMPO_NO_EDITABLE"
    assert _count(session, AuditLog) == antes


def test_edicion_de_symbol_decimals_y_asset_code_de_token(session: Session) -> None:
    """`symbol`, `decimals` y `asset_code` se editan con validación, unicidad y auditoría."""
    service = CatalogService(session)
    service.update_token(
        BASE,
        USDC_BASE,
        {"symbol": "USDC+", "decimals": 18, "asset_code": "USDC_BASE_V2"},
    )
    session.commit()

    fila = next(
        t
        for t in service.list_catalog()["tokens"]
        if t["chain_id"] == BASE and t["contract_address"] == USDC_BASE
    )
    assert fila["symbol"] == "USDC+"
    assert fila["decimals"] == 18
    assert fila["asset_code"] == "USDC_BASE_V2"

    (cambio,) = _audit(session, "catalog_token", "USDC_BASE")
    assert cambio.action == "update"
    assert cambio.before_json is not None and cambio.after_json is not None
    assert cambio.before_json["decimals"] == 6
    assert cambio.before_json["asset_code"] == "USDC_BASE"
    assert cambio.after_json["decimals"] == 18
    assert cambio.after_json["asset_code"] == "USDC_BASE_V2"

    antes = _count(session, AuditLog)
    with pytest.raises(DomainError) as decimal_invalido:
        service.update_token(BASE, USDC_BASE, {"decimals": -1})
    assert decimal_invalido.value.code == "DECIMALS_NO_VALIDOS"
    with pytest.raises(ConflictError) as asset_duplicado:
        service.update_token(BASE, USDC_BASE, {"asset_code": "USDC_POLYGON"})
    assert asset_duplicado.value.code == "ASSET_DUPLICADO"
    with pytest.raises(DomainError) as no_editable:
        service.update_token(BASE, USDC_BASE, {"contract_address": USDC_POLYGON})
    assert no_editable.value.code == "CAMPO_NO_EDITABLE"
    assert _count(session, AuditLog) == antes


def test_baja_conserva_filas_y_excluye_altas_y_sincronizacion(
    settings: Settings, session: Session
) -> None:
    """Escenario 6: la baja es lógica; carteras y transacciones siguen y el token deja de aceptarse."""
    token = ensure_chain_token(session, POLYGON, USDC_POLYGON)
    wallet = Wallet(alias="Cartera", address=WALLET_A, display_address=WALLET_A, is_active=True)
    session.add(wallet)
    session.flush()
    session.add(WalletToken(wallet_id=wallet.id, token_id=token.id))
    session.add(
        BlockchainTransaction(
            chain_id=POLYGON,
            tx_hash="0x" + "ab" * 32,
            log_index=0,
            block_number=10,
            block_timestamp=_ts(),
            token_id=token.id,
            asset_id=token.asset_id,
            wallet_id=wallet.id,
            direction="incoming",
            from_address=WALLET_A,
            to_address=WALLET_A,
            amount=1,
            confirmation_status="confirmed",
            confirmations=3,
        )
    )
    session.flush()
    session.commit()

    CatalogService(session).deactivate_token(POLYGON, USDC_POLYGON, reason="prueba")
    session.commit()

    fila = session.scalar(select(CatalogToken).where(CatalogToken.asset_code == "USDC_POLYGON"))
    assert fila is not None and fila.activo is False
    assert session.get(Wallet, wallet.id) is not None
    assert _count(session, WalletToken) == 1
    assert _count(session, BlockchainTransaction) == 1
    (baja,) = _audit(session, "catalog_token", "USDC_POLYGON")
    assert baja.action == "deactivate"
    assert baja.before_json is not None and baja.before_json["activo"] is True
    assert baja.after_json is not None and baja.after_json["activo"] is False

    with pytest.raises(DomainError) as alta:
        WalletRegistryService(session).register_wallet(
            WalletCreate(
                alias="Nueva",
                address="0x2222222222222222222222222222222222222222",
                chain_ids=[POLYGON],
                tokens=[WalletTokenIn(chain_id=POLYGON, contract_address=USDC_POLYGON)],
            )
        )
    assert alta.value.code == "TOKEN_NO_REGISTRADO"


def test_baja_de_red_sin_cambiar_tokens_y_sin_reactivar(session: Session) -> None:
    """CB-05 y RF-03: la baja de red no toca sus tokens; ni el alta ni la edición reactivan."""
    service = CatalogService(session)
    service.deactivate_network(BASE, reason="prueba")
    session.commit()

    tokens = {t["asset_code"]: t for t in service.list_catalog(include_inactive=True)["tokens"]}
    assert tokens["USDC_BASE"]["activo"] is True
    redes = {n["chain_id"]: n for n in service.list_catalog(include_inactive=True)["networks"]}
    assert redes[BASE]["activo"] is False

    service.update_network(BASE, {"explorer_url": "https://basescan.org/"})
    session.commit()
    activas = {n["chain_id"] for n in service.list_catalog()["networks"]}
    assert BASE not in activas
    with pytest.raises(DomainError) as alta:
        service.create_network(_net(chain_id=BASE, name="base"))
    assert alta.value.code == "RED_DUPLICADA"
    with pytest.raises(DomainError) as token:
        service.create_token(_token(chain_id=BASE, asset_code="NUEVO_BASE"))
    assert token.value.code == "RED_INACTIVA"
    with pytest.raises(NotFoundError):
        service.network_config(999999)


def test_enlace_explorador_usa_catalogo_con_red_inactiva(session: Session) -> None:
    """Escenario 10: el enlace de una transacción de red dada de baja usa el catálogo."""
    CatalogService(session).deactivate_network(POLYGON, reason="prueba")
    session.commit()

    assert (
        explorer_tx_url(session, POLYGON, "0x" + "cd" * 32)
        == "https://polygonscan.com/tx/0x" + "cd" * 32
    )
    assert explorer_tx_url(session, POLYGON, "no-es-hash") is None
    assert explorer_tx_url(session, 999999, "0x" + "cd" * 32) is None


# --- Casos de borde ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("name", "   "),
        ("explorer_url", ""),
        ("rpc_url", "  "),
    ],
)
def test_casos_de_borde_catalogo_red_vacia_se_rechaza(
    session: Session, campo: str, valor: str
) -> None:
    """CB-01: nombre, explorer o RPC vacíos o con espacios se rechazan antes de tocar la base."""
    service = CatalogService(session)
    datos: dict[str, Any] = {campo: valor}
    with pytest.raises(DomainError) as exc:
        service.create_network(_net(**datos))
    assert exc.value.code in {"CAMPO_VACIO", "EXPLORER_NO_VALIDO", "RPC_URL_NO_VALIDA"}
    assert session.scalar(select(CatalogNetwork).where(CatalogNetwork.chain_id == OPTIMISM)) is None


def test_casos_de_borde_catalogo_campos_nulos_y_simbolo_vacio(session: Session) -> None:
    """CB-01: un nulo no llega al servicio (esquema); un símbolo vacío se rechaza."""
    with pytest.raises(ValidationError):
        _net(name=None)
    with pytest.raises(ValidationError):
        _token(symbol=None)
    with pytest.raises(DomainError) as exc:
        CatalogService(session).create_token(_token(symbol="  "))
    assert exc.value.code == "CAMPO_VACIO"


def test_casos_de_borde_catalogo_checksum_mixto_incorrecto_se_rechaza(session: Session) -> None:
    """Escenario 4: una mezcla de mayúsculas y minúsculas con checksum incorrecto se rechaza."""
    # Cambiar la caja de una sola letra del USDC de Base rompe el checksum y deja la mezcla.
    posicion = next(i for i, c in enumerate(USDC_BASE) if i > 1 and c.isalpha())
    erroneo = USDC_BASE[:posicion] + USDC_BASE[posicion].swapcase() + USDC_BASE[posicion + 1 :]
    assert not Web3.is_checksum_address(erroneo)
    with pytest.raises(DomainError) as exc:
        CatalogService(session).create_token(_token(contract_address=erroneo, asset_code="ERR"))
    assert exc.value.code == "DIRECCION_NO_VALIDA"


def test_casos_de_borde_catalogo_conflicto_concurrente_sin_traza_sql(
    session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """CB-06: si la restricción única rechaza el alta, el servicio devuelve conflicto sin SQL."""
    monkeypatch.setattr(catalog_ops.catalog, "get_network", lambda *args: None)
    monkeypatch.setattr(catalog_ops.catalog, "get_network_by_name", lambda *args: None)

    with pytest.raises(ConflictError) as exc:
        CatalogService(session).create_network(_net(chain_id=BASE, name="base-dup"))
    assert exc.value.code == "RED_DUPLICADA"
    assert "INSERT" not in exc.value.message and "SQL" not in exc.value.message.upper()


# --- Prueba del RPC (escenario 7, CB-02 a CB-04, RNF-02) --------------------------------------


def test_probe_informa_conectividad_y_chain_id_sin_escribir(
    session: Session, fake_web3: type[FakeWeb3]
) -> None:
    """Escenario 7: conectividad y coincidencia de chain_id; no hay escrituras en la base."""
    fake_web3.remote_chain = BASE
    antes = (_count(session, CatalogNetwork), _count(session, AuditLog))

    resultado = CatalogService(session).probe_network(BASE)

    assert resultado["ok"] is True
    assert resultado["matches"] is True
    assert resultado["remote_chain_id"] == BASE
    assert (_count(session, CatalogNetwork), _count(session, AuditLog)) == antes


def test_probe_informa_chain_id_distinto(session: Session, fake_web3: type[FakeWeb3]) -> None:
    """CB-04: el chain_id remoto distinto se informa y no modifica datos."""
    fake_web3.remote_chain = POLYGON

    resultado = CatalogService(session).probe_network(BASE)

    assert resultado["ok"] is True
    assert resultado["matches"] is False
    assert "no coincide" in resultado["message"]


def test_probe_sin_respuesta_sustituye_la_url(session: Session, fake_web3: type[FakeWeb3]) -> None:
    """CB-03 y RNF-02: el fallo informa con el endpoint sustituido por un marcador, sin clave."""
    service = CatalogService(session)
    service.update_network(BASE, {"rpc_url": SECRET_URL})
    session.commit()
    fake_web3.error = ConnectionError(f"no conecta con {SECRET_URL}")

    resultado = service.probe_network(BASE)

    assert resultado["ok"] is False
    assert resultado["matches"] is False
    assert "<endpoint>" in resultado["message"]
    assert SECRET not in str(resultado)
    assert SECRET_URL not in str(resultado)


def test_probe_no_admite_red_inexistente(session: Session) -> None:
    """La prueba exige una red del catálogo; una desconocida devuelve no encontrada."""
    with pytest.raises(NotFoundError) as exc:
        CatalogService(session).probe_network(999999)
    assert exc.value.code == "CATALOGO_NO_ENCONTRADO"


# --- Cuaderno (escenario 11) ------------------------------------------------------------------


def test_cuaderno_enmascara_url_rpc(session: Session, fake_web3: type[FakeWeb3]) -> None:
    """Escenario 11: la tabla y el aviso de prueba enmascaran la URL y nunca muestran la clave."""
    service = CatalogService(session)
    service.update_network(POLYGON, {"rpc_url": SECRET_URL})
    session.commit()
    fake_web3.remote_chain = POLYGON
    resultado = service.probe_network(POLYGON)

    html_red = catalog_ui.render_network_table(service.list_catalog()["networks"])
    html_prueba = catalog_ui.render_probe(resultado)

    assert "rpc.example.test/…" in html_red
    assert SECRET not in html_red and SECRET not in html_prueba
    assert "rpc.example.test" not in html_prueba


def test_cuaderno_estado_inactiva_lleva_distintivo(session: Session) -> None:
    """El estado inactivo se muestra como distintivo «inactiva», igual que «activa»."""
    service = CatalogService(session)
    service.deactivate_token(BASE, USDC_BASE, reason="prueba")
    session.commit()

    html_tabla = catalog_ui.render_token_table(
        service.list_catalog(include_inactive=True)["tokens"]
    )

    assert '<span class="cm-badge">activa</span>' in html_tabla
    assert '<span class="cm-badge-inactive">inactiva</span>' in html_tabla
    assert "dada de baja" not in html_tabla
    assert ".cm-badge-inactive" in catalog_ui.style_tag().value


def test_cuaderno_show_catalog_devuelve_vbox(settings: Settings) -> None:
    """El cuaderno se construye con su función de entrada, sin lanzar la UI."""
    import ipywidgets as widgets

    tablero = catalog_ui.show_catalog(settings)

    assert isinstance(tablero, widgets.VBox)


def test_cuaderno_nombre_explorador_y_rpc_son_editables(settings: Settings, engine: Engine) -> None:
    """Nombre, explorador y RPC están habilitados al dar de alta y al editar; chain_id no."""
    import ipywidgets as widgets

    tablero = catalog_ui.show_catalog(settings)
    pestanas = next(c for c in tablero.children if isinstance(c, widgets.Tab))
    red_form = next(c for c in pestanas.children[0].children if isinstance(c, widgets.VBox))
    selector, chain, name, explorer, rpc, inicio, _botones = red_form.children

    assert selector.value == catalog_ui.NEW
    assert not chain.disabled and not name.disabled
    assert not explorer.disabled and not rpc.disabled and not inicio.disabled

    selector.value = BASE
    assert name.value == "base"
    assert explorer.value == "https://basescan.org"
    # La URL guardada no se envía al widget; vacío conserva la actual al guardar.
    assert rpc.value == ""
    assert "conserva la actual" in rpc.placeholder
    assert inicio.value == "2026-01-02"
    assert chain.disabled
    assert not name.disabled and not explorer.disabled and not rpc.disabled and not inicio.disabled


def test_cuaderno_error_se_sanea(session: Session) -> None:
    """Los errores pasan por el criterio común: un error con URL no expone la clave."""
    error = DomainError(f"fallo en {SECRET_URL}")
    html_error = catalog_ui.render_error(error)

    assert SECRET not in html_error
    assert "&lt;endpoint&gt;" in html_error


def test_cuaderno_error_no_filtra_parametros_de_sqlalchemy() -> None:
    """Una excepción inesperada no muestra los valores de la fila ni el mensaje original."""
    causa = Exception(f"UNIQUE constraint failed [parameters: ('{SECRET}', 1)]")
    error = OperationalError("INSERT ...", {}, causa)
    html_error = catalog_ui.render_error(error)

    assert SECRET not in html_error
    assert "[parameters:" not in html_error
    assert "UNIQUE constraint failed" not in html_error
    assert "No se pudo completar la acción" in html_error


def test_fecha_inicio_por_red_se_edita_y_se_valida(session: Session) -> None:
    """`sync_start_date` se edita por red; vacía significa bloque 0 y formato inválido se rechaza."""
    service = CatalogService(session)
    service.update_network(BASE, {"sync_start_date": date(2025, 1, 1)})
    session.commit()

    assert service.network_config(BASE).sync_start_date == date(2025, 1, 1)
    (cambio,) = _audit(session, "catalog_network", str(BASE))
    assert cambio.after_json is not None and cambio.after_json["sync_start_date"] == "2025-01-01"

    service.update_network(BASE, {"sync_start_date": None})
    session.commit()
    assert service.network_config(BASE).sync_start_date is None

    with pytest.raises(ValidationError):
        _net(sync_start_date="2025-01-01")
    with pytest.raises(DomainError) as invalida:
        service.update_network(BASE, {"sync_start_date": "2025-01-01"})
    assert invalida.value.code == "FECHA_NO_VALIDA"


def test_servicio_no_guarda_clave_rpc_en_auditoria(session: Session) -> None:
    """La auditoría y el listado enmascaran la URL del RPC; la fila conserva el endpoint completo."""
    url = "https://bnb.gateway.tenderly.co/jm3N5Xsw84XodHisqqBTZ"
    service = CatalogService(session)
    service.create_network(_net(chain_id=56, name="bsc", rpc_url=url))
    session.commit()

    (alta,) = _audit(session, "catalog_network", "56")
    assert alta.after_json is not None
    assert alta.after_json["rpc_url"] == "https://bnb.gateway.tenderly.co/…"
    assert "jm3N5Xsw84XodHisqqBTZ" not in str(alta.after_json)
    assert service.network_config(56).rpc_url == url
    redes = {n["chain_id"]: n for n in service.list_catalog()["networks"]}
    assert "jm3N5Xsw84XodHisqqBTZ" not in str(redes[56])


def test_network_config_lleva_url_de_rpc(session: Session) -> None:
    """``NetworkConfig`` toma la URL del RPC desde la fila activa del catálogo."""
    cfg = CatalogService(session).network_config(BASE)

    assert isinstance(cfg, NetworkConfig)
    assert cfg.rpc_url == "https://mainnet.base.org"
    assert cfg.name == "base"


def test_baja_y_alta_de_nuevo_de_token_sin_duplicar_contrato(session: Session) -> None:
    """Un token dado de baja vuelve a activarse sobre la misma fila y sin duplicar contrato."""
    service = CatalogService(session)
    service.deactivate_token(POLYGON, USDC_POLYGON, reason="prueba")
    session.commit()

    with pytest.raises(ConflictError) as duplicado:
        service.create_token(
            _token(chain_id=POLYGON, contract_address=USDC_POLYGON, asset_code="OTRO_POLYGON")
        )
    assert duplicado.value.code == "TOKEN_DUPLICADO"

    def filas_contrato() -> list[CatalogToken]:
        return list(
            session.scalars(
                select(CatalogToken).where(
                    CatalogToken.chain_id == POLYGON,
                    CatalogToken.contract_address == USDC_POLYGON,
                )
            ).all()
        )

    assert len(filas_contrato()) == 1 and filas_contrato()[0].activo is False

    reactivado = service.reactivate_token(
        POLYGON,
        USDC_POLYGON,
        {"symbol": "USDCx", "decimals": 18, "asset_code": "USDC_POLYGON_V2"},
        reason="prueba",
    )
    session.commit()

    assert reactivado.activo is True
    assert reactivado.decimals == 18
    assert reactivado.asset_code == "USDC_POLYGON_V2"
    assert len(filas_contrato()) == 1
    altas = [
        registro
        for registro in _audit(session, "catalog_token", "USDC_POLYGON")
        if registro.action == "reactivate"
    ]
    assert len(altas) == 1
    assert altas[0].before_json is not None and altas[0].after_json is not None
    assert altas[0].before_json["activo"] is False
    assert altas[0].after_json["activo"] is True
    assert altas[0].after_json["asset_code"] == "USDC_POLYGON_V2"

    with pytest.raises(DomainError) as ya_activo:
        service.reactivate_token(POLYGON, USDC_POLYGON)
    assert ya_activo.value.code == "YA_ACTIVO"


def test_alta_de_nuevo_de_token_con_red_dada_de_baja_se_rechaza(session: Session) -> None:
    """No se reactiva un token si su red sigue dada de baja."""
    service = CatalogService(session)
    service.deactivate_network(BASE)
    service.deactivate_token(BASE, USDC_BASE)
    session.commit()

    with pytest.raises(DomainError) as red_inactiva:
        service.reactivate_token(BASE, USDC_BASE)
    assert red_inactiva.value.code == "RED_INACTIVA"


def test_cuaderno_un_boton_da_de_alta_y_reactiva_token(settings: Settings, engine: Engine) -> None:
    """Un solo botón «Dar de alta» crea un token nuevo o reactiva uno dado de baja."""
    import ipywidgets as widgets

    tablero = catalog_ui.show_catalog(settings)
    pestanas = next(c for c in tablero.children if isinstance(c, widgets.Tab))
    token_form = next(c for c in pestanas.children[1].children if isinstance(c, widgets.VBox))
    selector, red, contrato, symbol, decimals, asset, fila = token_form.children
    alta, guardar, baja, _confirmar = fila.children
    clave_base = f"{BASE}:{USDC_BASE}"
    assert alta.description == "Dar de alta"

    selector.value = clave_base
    assert red.disabled and contrato.disabled
    assert not symbol.disabled and not decimals.disabled and not asset.disabled
    assert alta.disabled and not guardar.disabled and not baja.disabled

    with Session(engine) as sesion:
        CatalogService(sesion).deactivate_token(BASE, USDC_BASE)
        sesion.commit()

    selector.value = catalog_ui.NEW
    selector.value = clave_base
    assert not symbol.disabled and not decimals.disabled and not asset.disabled
    assert not alta.disabled and guardar.disabled and baja.disabled

    decimals.value = 18
    asset.value = "USDC_BASE_V2"
    alta.click()

    with Session(engine) as sesion:
        filas = sesion.scalars(
            select(CatalogToken).where(
                CatalogToken.chain_id == BASE, CatalogToken.contract_address == USDC_BASE
            )
        ).all()
        assert len(filas) == 1
        assert filas[0].activo is True
        assert filas[0].decimals == 18
        assert filas[0].asset_code == "USDC_BASE_V2"
