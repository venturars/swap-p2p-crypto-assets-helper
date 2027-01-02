"""Catálogo de redes y tokens: alta, edición, baja lógica, validación local y auditoría.

El servicio recibe una ``Session`` inyectada y no hace commit: la transacción la cierra quien
llama. La URL del RPC del catálogo no se incluye en mensajes de error ni en la salida de la
prueba de conectividad.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import exc as sa_exc
from sqlalchemy.orm import Session
from web3 import Web3

from crypto_manager.blockchain.networks import NetworkConfig, network_config_from_row
from crypto_manager.blockchain.rpc import probe_endpoint
from crypto_manager.models import CatalogNetwork, CatalogToken
from crypto_manager.operations.errors import ConflictError, DomainError, NotFoundError
from crypto_manager.operations.schemas import NetworkCreate, TokenCreate
from crypto_manager.repositories import catalog
from crypto_manager.repositories.audit import record_audit

ENTITY_NETWORK = "catalog_network"
ENTITY_TOKEN = "catalog_token"
NETWORK_EDITABLE = frozenset({"name", "explorer_url", "rpc_url", "sync_start_date"})
TOKEN_EDITABLE = frozenset({"symbol", "decimals", "asset_code"})
NAME_MAX = 32
URL_MAX = 255
RPC_URL_MAX = 500
CONTRACT_LEN = 42
SYMBOL_MAX = 32
ASSET_CODE_MAX = 32
PROBE_TIMEOUT = 5.0
_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


def _text(value: object, field: str, max_len: int, code: str = "CAMPO_VACIO") -> str:
    """Recorta y valida un texto no vacío; cualquier otro tipo se rechaza."""
    if not isinstance(value, str):
        raise DomainError(f"{field} debe ser texto", code="CAMPO_NO_VALIDO")
    clean = value.strip()
    if not clean:
        raise DomainError(f"{field} no puede estar vacío", code=code)
    if len(clean) > max_len:
        raise DomainError(f"{field} no puede superar {max_len} caracteres", code="CAMPO_LARGO")
    return clean


def _chain_id(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise DomainError("chain_id debe ser un entero mayor que 0", code="CHAIN_ID_NO_VALIDO")
    return value


def _url(value: object, field: str, max_len: int, code: str, *, https_only: bool = False) -> str:
    clean = _text(value, field, max_len, code=code)
    parts = urlsplit(clean)
    schemes = {"https"} if https_only else {"http", "https"}
    if parts.scheme not in schemes or not parts.netloc:
        esquema = "https" if https_only else "http o https"
        raise DomainError(f"{field} debe ser una URL {esquema}", code=code)
    return clean


def _explorer_url(value: object) -> str:
    return _url(value, "explorer_url", URL_MAX, "EXPLORER_NO_VALIDO", https_only=True)


def _rpc_url(value: object) -> str:
    return _url(value, "rpc_url", RPC_URL_MAX, "RPC_URL_NO_VALIDA")


def _sync_start_date(value: object) -> date | None:
    if value is None or value == "":
        return None
    if type(value) is date:
        return value
    raise DomainError(
        "sync_start_date debe ser una fecha AAAA-MM-DD o vacía", code="FECHA_NO_VALIDA"
    )


def _decimals(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise DomainError(
            "decimals debe ser un entero mayor o igual que 0", code="DECIMALS_NO_VALIDOS"
        )
    return value


def _contract_address(value: object) -> str:
    """Devuelve la dirección en EIP-55; rechaza un checksum incorrecto si hay mayúsculas mixtas."""
    clean = _text(value, "contract_address", CONTRACT_LEN, code="DIRECCION_NO_VALIDA")
    if not _ADDRESS_RE.match(clean):
        raise DomainError(
            "contract_address debe tener el formato 0x más 40 caracteres hexadecimales",
            code="DIRECCION_NO_VALIDA",
        )
    body = clean[2:]
    mixed_case = body != body.lower() and body != body.upper()
    if mixed_case and not Web3.is_checksum_address(clean):
        raise DomainError(
            "contract_address tiene un checksum EIP-55 incorrecto", code="DIRECCION_NO_VALIDA"
        )
    return Web3.to_checksum_address(clean)


def _mask_rpc_url(value: str) -> str:
    """Esquema y host sin ruta ni consulta, para no exponer la clave del nodo en auditoría ni listados."""
    parts = urlsplit(str(value or ""))
    if not parts.scheme or not parts.netloc:
        return "—"
    base = f"{parts.scheme}://{parts.netloc}"
    return f"{base}/…" if parts.path or parts.query else base


def _network_view(row: CatalogNetwork) -> dict[str, Any]:
    """Campos del catálogo con la URL del RPC enmascarada: nunca lleva la clave a `audit_log`."""
    return {
        "chain_id": row.chain_id,
        "name": row.name,
        "explorer_url": row.explorer_url,
        "rpc_url": _mask_rpc_url(row.rpc_url),
        "sync_start_date": row.sync_start_date,
        "activo": row.activo,
    }


def _token_view(row: CatalogToken) -> dict[str, Any]:
    return {
        "chain_id": row.chain_id,
        "contract_address": row.contract_address,
        "symbol": row.symbol,
        "decimals": row.decimals,
        "asset_code": row.asset_code,
        "activo": row.activo,
    }


class CatalogService:
    """Operaciones del catálogo con validación local, unicidad y auditoría."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # Lectura

    def list_catalog(self, *, include_inactive: bool = False) -> dict[str, list[dict[str, Any]]]:
        networks = catalog.list_networks(self.session, include_inactive=include_inactive)
        tokens = catalog.list_tokens(self.session, include_inactive=include_inactive)
        return {
            "networks": [_network_view(row) for row in networks],
            "tokens": [_token_view(row) for row in tokens],
        }

    # Redes

    def create_network(self, data: NetworkCreate, *, reason: str = "") -> CatalogNetwork:
        chain_id = _chain_id(data.chain_id)
        name = _text(data.name, "name", NAME_MAX)
        explorer_url = _explorer_url(data.explorer_url)
        rpc_url = _rpc_url(data.rpc_url)
        if (
            catalog.get_network(self.session, chain_id) is not None
            or catalog.get_network_by_name(self.session, name) is not None
        ):
            raise ConflictError("Ya existe una red con ese chain_id o nombre", code="RED_DUPLICADA")
        row = CatalogNetwork(
            chain_id=chain_id,
            name=name,
            explorer_url=explorer_url,
            rpc_url=rpc_url,
            sync_start_date=_sync_start_date(data.sync_start_date),
            activo=True,
        )
        self.session.add(row)
        self._flush("RED_DUPLICADA", "Ya existe una red con ese chain_id o nombre")
        record_audit(
            self.session,
            ENTITY_NETWORK,
            chain_id,
            "create",
            None,
            _network_view(row),
            reason=reason or "Alta de red en el catálogo",
        )
        self._flush("RED_DUPLICADA", "Ya existe una red con ese chain_id o nombre")
        return row

    def update_network(
        self, chain_id: int, changes: Mapping[str, object], *, reason: str = ""
    ) -> CatalogNetwork:
        row = self._network_or_raise(chain_id)
        self._check_editable(changes, NETWORK_EDITABLE)
        before = _network_view(row)
        self._apply_network_changes(row, changes)
        after = _network_view(row)
        if after == before:
            return row
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la edición")
        record_audit(
            self.session,
            ENTITY_NETWORK,
            chain_id,
            "update",
            before,
            after,
            reason=reason or "Edición de red en el catálogo",
        )
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la edición")
        return row

    def deactivate_network(self, chain_id: int, *, reason: str = "") -> CatalogNetwork:
        row = self._network_or_raise(chain_id)
        if not row.activo:
            raise DomainError("La red ya está dada de baja", code="YA_DADA_DE_BAJA")
        before = _network_view(row)
        row.activo = False
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la baja")
        record_audit(
            self.session,
            ENTITY_NETWORK,
            chain_id,
            "deactivate",
            before,
            _network_view(row),
            reason=reason or "Baja lógica de red en el catálogo",
        )
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la baja")
        return row

    # Tokens

    def create_token(self, data: TokenCreate, *, reason: str = "") -> CatalogToken:
        chain_id = _chain_id(data.chain_id)
        network = catalog.get_network(self.session, chain_id)
        if network is None:
            raise NotFoundError("La red no está en el catálogo", code="RED_NO_REGISTRADA")
        if not network.activo:
            raise DomainError("La red está dada de baja en el catálogo", code="RED_INACTIVA")
        contract_address = _contract_address(data.contract_address)
        symbol = _text(data.symbol, "symbol", SYMBOL_MAX)
        decimals = _decimals(data.decimals)
        asset_code = _text(data.asset_code, "asset_code", ASSET_CODE_MAX)
        if catalog.get_token(self.session, chain_id, contract_address) is not None:
            raise ConflictError("Ya existe ese token en la red", code="TOKEN_DUPLICADO")
        if catalog.get_token_by_asset(self.session, asset_code) is not None:
            raise ConflictError("Ya existe un token con ese asset_code", code="ASSET_DUPLICADO")
        row = CatalogToken(
            chain_id=chain_id,
            contract_address=contract_address,
            symbol=symbol,
            decimals=decimals,
            asset_code=asset_code,
            activo=True,
        )
        self.session.add(row)
        self._flush("TOKEN_DUPLICADO", "Ya existe ese token o asset_code")
        record_audit(
            self.session,
            ENTITY_TOKEN,
            asset_code,
            "create",
            None,
            _token_view(row),
            reason=reason or "Alta de token en el catálogo",
        )
        self._flush("TOKEN_DUPLICADO", "Ya existe ese token o asset_code")
        return row

    def update_token(
        self,
        chain_id: int,
        contract_address: str,
        changes: Mapping[str, object],
        *,
        reason: str = "",
    ) -> CatalogToken:
        row = self._token_or_raise(chain_id, contract_address)
        self._check_editable(changes, TOKEN_EDITABLE)
        before = _token_view(row)
        self._apply_token_changes(row, changes)
        after = _token_view(row)
        if after == before:
            return row
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la edición")
        record_audit(
            self.session,
            ENTITY_TOKEN,
            before["asset_code"],
            "update",
            before,
            after,
            reason=reason or "Edición de token en el catálogo",
        )
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la edición")
        return row

    def deactivate_token(
        self, chain_id: int, contract_address: str, *, reason: str = ""
    ) -> CatalogToken:
        row = self._token_or_raise(chain_id, contract_address)
        if not row.activo:
            raise DomainError("El token ya está dado de baja", code="YA_DADA_DE_BAJA")
        before = _token_view(row)
        row.activo = False
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la baja")
        record_audit(
            self.session,
            ENTITY_TOKEN,
            before["asset_code"],
            "deactivate",
            before,
            _token_view(row),
            reason=reason or "Baja lógica de token en el catálogo",
        )
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente la baja")
        return row

    def reactivate_token(
        self,
        chain_id: int,
        contract_address: str,
        changes: Mapping[str, object] | None = None,
        *,
        reason: str = "",
    ) -> CatalogToken:
        """Da de alta de nuevo un token dado de baja, reutilizando su única fila por red-contrato."""
        row = self._token_or_raise(chain_id, contract_address)
        if row.activo:
            raise DomainError("El token ya está activo", code="YA_ACTIVO")
        network = catalog.get_network(self.session, row.chain_id)
        if network is None or not network.activo:
            raise DomainError("La red está dada de baja en el catálogo", code="RED_INACTIVA")
        cambios = dict(changes or {})
        self._check_editable(cambios, TOKEN_EDITABLE)
        before = _token_view(row)
        self._apply_token_changes(row, cambios)
        row.activo = True
        after = _token_view(row)
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente el alta")
        record_audit(
            self.session,
            ENTITY_TOKEN,
            before["asset_code"],
            "reactivate",
            before,
            after,
            reason=reason or "Alta de nuevo de token en el catálogo",
        )
        self._flush("CATALOGO_CONFLICTO", "El catálogo cambió: reintente el alta")
        return row

    def _apply_network_changes(self, row: CatalogNetwork, changes: Mapping[str, object]) -> None:
        """Valida y aplica los campos editables de una red, sin escribir la sesión."""
        if "name" in changes:
            name = _text(changes["name"], "name", NAME_MAX)
            otro = catalog.get_network_by_name(self.session, name)
            if otro is not None and otro.chain_id != row.chain_id:
                raise ConflictError("Ya existe una red con ese nombre", code="RED_DUPLICADA")
            row.name = name
        if "explorer_url" in changes:
            row.explorer_url = _explorer_url(changes["explorer_url"])
        if "rpc_url" in changes:
            row.rpc_url = _rpc_url(changes["rpc_url"])
        if "sync_start_date" in changes:
            row.sync_start_date = _sync_start_date(changes["sync_start_date"])

    def _apply_token_changes(self, row: CatalogToken, changes: Mapping[str, object]) -> None:
        """Valida y aplica los campos editables de un token, sin escribir la sesión."""
        if "symbol" in changes:
            row.symbol = _text(changes["symbol"], "symbol", SYMBOL_MAX)
        if "decimals" in changes:
            row.decimals = _decimals(changes["decimals"])
        if "asset_code" in changes:
            asset_code = _text(changes["asset_code"], "asset_code", ASSET_CODE_MAX)
            otro = catalog.get_token_by_asset(self.session, asset_code)
            if otro is not None and (
                otro.chain_id,
                otro.contract_address,
            ) != (row.chain_id, row.contract_address):
                raise ConflictError("Ya existe un token con ese asset_code", code="ASSET_DUPLICADO")
            row.asset_code = asset_code

    # Prueba del RPC y configuración para consumidores

    def network_config(self, chain_id: int, *, include_inactive: bool = False) -> NetworkConfig:
        """Configuración de la red del catálogo; una red dada de baja solo si se pide."""
        row = self._network_or_raise(chain_id)
        if not row.activo and not include_inactive:
            raise DomainError("La red está dada de baja en el catálogo", code="RED_INACTIVA")
        return network_config_from_row(
            chain_id=row.chain_id,
            name=row.name,
            rpc_url=row.rpc_url,
            explorer_url=row.explorer_url,
            sync_start_date=row.sync_start_date,
        )

    def probe_network(self, chain_id: int, *, timeout: float = PROBE_TIMEOUT) -> dict[str, Any]:
        """Prueba de solo lectura del RPC de la red: conectividad y coincidencia de chain_id.

        Usa la URL del catálogo. No escribe filas ni auditoría, y el resultado nunca incluye
        la URL.
        """
        row = self._network_or_raise(chain_id)
        base: dict[str, Any] = {
            "chain_id": row.chain_id,
            "name": row.name,
        }
        result = probe_endpoint(
            self.network_config(chain_id, include_inactive=True), row.rpc_url, timeout
        )
        return {
            **base,
            "ok": result.ok,
            "remote_chain_id": result.remote_chain_id,
            "matches": result.matches,
            "message": result.message,
        }

    # Auxiliares

    def _network_or_raise(self, chain_id: int) -> CatalogNetwork:
        row = catalog.get_network(self.session, _chain_id(chain_id))
        if row is None:
            raise NotFoundError("La red no está en el catálogo", code="CATALOGO_NO_ENCONTRADO")
        return row

    def _token_or_raise(self, chain_id: int, contract_address: str) -> CatalogToken:
        row = catalog.get_token(
            self.session, _chain_id(chain_id), _contract_address(contract_address)
        )
        if row is None:
            raise NotFoundError("El token no está en el catálogo", code="CATALOGO_NO_ENCONTRADO")
        return row

    @staticmethod
    def _check_editable(changes: Mapping[str, object], editable: frozenset[str]) -> None:
        for field in changes:
            if field not in editable:
                raise DomainError(f"El campo {field} no es editable", code="CAMPO_NO_EDITABLE")

    def _flush(self, code: str, message: str) -> None:
        """Escribe en la base; una restricción única se devuelve como conflicto sin traza SQL."""
        try:
            self.session.flush()
        except sa_exc.IntegrityError:
            self.session.rollback()
            raise ConflictError(message, code=code) from None
