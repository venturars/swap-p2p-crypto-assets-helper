"""Registro auditado de carteras propias: alta, edición, baja, bloqueo y purga.

Las operaciones no llaman a ningún RPC. Cada alta, edición o baja y su ``audit_log`` se
escriben en la sesión del llamador; el llamador confirma o revierte la transacción.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from crypto_manager.blockchain.networks import validate_contract
from crypto_manager.blockchain.wallets import ensure_chain_token, normalize_evm_address
from crypto_manager.config.constants import DISPLAY_TZ
from crypto_manager.models import (
    AuditLog,
    BlockchainTransaction,
    SyncHistory,
    TaxEvent,
    TaxLot,
    Token,
    TransferLink,
    TransferLinkLeg,
    Wallet,
    WalletNetwork,
    WalletToken,
)
from crypto_manager.models.types import utcnow
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import WalletCreate, WalletEdit
from crypto_manager.repositories import catalog
from crypto_manager.repositories.audit import record_audit

# Plazo de bloqueo en años naturales tras el evento. Orientativo: la norma concreta
# queda pendiente de verificación legal. Cambiarlo aquí cambia todos los plazos.
BLOCK_YEARS = 6
ALIAS_MIN = 1
ALIAS_MAX = 128
WALLET_ENTITY = "wallet"
PURGE_REASON = "purga al vencer el bloqueo"
ADDRESS_ABBREV_HEAD = 6
ADDRESS_ABBREV_TAIL = 4


def block_until(event_at: datetime) -> datetime:
    """31 de diciembre a las 23:59:59 (Europe/Madrid) del sexto año natural posterior.

    Devuelve un datetime aware en UTC, listo para guardarse.
    """
    tz = ZoneInfo(DISPLAY_TZ)
    local_year = event_at.astimezone(tz).year
    end = datetime(local_year + BLOCK_YEARS, 12, 31, 23, 59, 59, tzinfo=tz)
    return end.astimezone(ZoneInfo("UTC"))


def _abbrev(address: str) -> str:
    """Dirección abreviada para mensajes: primeros 6 y últimos 4 caracteres."""
    if len(address) <= ADDRESS_ABBREV_HEAD + ADDRESS_ABBREV_TAIL:
        return address
    return f"{address[:ADDRESS_ABBREV_HEAD]}…{address[-ADDRESS_ABBREV_TAIL:]}"


def _network_name(session: Session, chain_id: int) -> str:
    """Nombre de la red en el catálogo, incluidas las dadas de baja; el chain_id si no existe."""
    row = catalog.get_network(session, chain_id)
    return row.name if row is not None else str(chain_id)


def _wallet_snapshot(wallet: Wallet) -> dict[str, Any]:
    """Estado de la cartera para auditoría. Nunca incluye valores de RPC."""
    return {
        "alias": wallet.alias,
        "address": wallet.address,
        "display_address": wallet.display_address,
        "is_active": wallet.is_active,
        "networks": sorted(n.chain_id for n in wallet.networks),
        "tokens": sorted(t.token.contract_address for t in wallet.tokens),
    }


def _validate_alias(alias: str) -> str:
    cleaned = alias.strip()
    if not ALIAS_MIN <= len(cleaned) <= ALIAS_MAX:
        raise DomainError(
            f"El alias debe tener entre {ALIAS_MIN} y {ALIAS_MAX} caracteres",
            code="ALIAS_NO_VALIDO",
        )
    return cleaned


def _validate_networks(session: Session, chain_ids: list[int]) -> list[int]:
    """Comprueba que cada red exista y esté activa en el catálogo."""
    if not chain_ids:
        raise DomainError("La cartera necesita al menos una red", code="RED_OBLIGATORIA")
    unique = sorted(set(chain_ids))
    for chain_id in unique:
        row = catalog.get_network(session, chain_id)
        if row is None or not row.activo:
            raise DomainError(f"Red no soportada: chain_id={chain_id}", code="RED_NO_SOPORTADA")
    return unique


class WalletRegistryService:
    """Alta, edición, baja, lectura, bloqueo y purga del registro de carteras."""

    def __init__(self, session: Session) -> None:
        self.session = session

    # Lecturas --------------------------------------------------------------

    def list_catalog(self) -> dict[str, Any]:
        """Redes y tokens activos del catálogo que se pueden elegir. No crea filas."""
        active = catalog.list_networks(self.session)
        networks = [{"chain_id": row.chain_id, "name": row.name} for row in active]
        network_ids = {row.chain_id for row in active}
        tokens = [
            {
                "chain_id": row.chain_id,
                "network": _network_name(self.session, row.chain_id),
                "contract_address": row.contract_address,
                "asset_code": row.asset_code,
            }
            for row in catalog.list_tokens(self.session)
            if row.chain_id in network_ids
        ]
        return {"networks": networks, "tokens": tokens}

    def list_wallets(self) -> list[dict[str, Any]]:
        """Carteras activas, sin bloqueo, ordenadas por id."""
        wallets = self.session.scalars(
            select(Wallet).where(Wallet.is_active.is_(True)).order_by(Wallet.id)
        ).all()
        return [self._wallet_view(wallet) for wallet in wallets]

    def get_wallet(self, wallet_id: int) -> dict[str, Any]:
        """Una cartera activa. Lanza ``NotFoundError`` si no existe o está dada de baja."""
        return self._wallet_view(self._active_wallet(wallet_id))

    # Alta, edición y baja --------------------------------------------------

    def register_wallet(self, data: WalletCreate, *, reason: str = "") -> dict[str, Any]:
        """Da de alta una cartera con sus redes y tokens y registra ``create`` en auditoría."""
        alias = _validate_alias(data.alias)
        normalized, checksum = self._validate_address(data.address)
        duplicate = self.session.scalars(select(Wallet).where(Wallet.address == normalized)).first()
        if duplicate is not None:
            raise DomainError(
                f"La dirección {_abbrev(normalized)} ya está registrada",
                code="DIRECCION_DUPLICADA",
            )
        networks = _validate_networks(self.session, data.chain_ids)
        tokens = self._resolve_tokens(data.tokens, networks)

        wallet = Wallet(alias=alias, address=normalized, display_address=checksum, is_active=True)
        wallet.networks = [WalletNetwork(chain_id=chain_id) for chain_id in networks]
        wallet.tokens = [WalletToken(token_id=token.id) for token in tokens]
        self.session.add(wallet)
        self.session.flush()
        record_audit(
            self.session,
            WALLET_ENTITY,
            wallet.id,
            "create",
            None,
            _wallet_snapshot(wallet),
            reason=reason,
        )
        return self._wallet_view(wallet)

    def edit_wallet(self, wallet_id: int, data: WalletEdit, *, reason: str = "") -> dict[str, Any]:
        """Cambia alias, redes y tokens de una cartera activa y bloquea el valor anterior."""
        wallet = self._active_wallet(wallet_id)
        alias = _validate_alias(data.alias)
        networks = _validate_networks(self.session, data.chain_ids)
        current_chains = {n.chain_id for n in wallet.networks}
        removed = current_chains - set(networks)
        followed = {t.token.chain_id for t in wallet.tokens}
        if removed & followed:
            raise DomainError(
                "No se puede quitar una red que tiene tokens seguidos; quítelos antes",
                code="RED_CON_TOKENS_SEGUIDOS",
            )
        tokens = self._resolve_tokens(data.tokens, networks)

        before = _wallet_snapshot(wallet)
        wallet.alias = alias
        self._sync_networks(wallet, networks)
        self._sync_tokens(wallet, tokens)
        self.session.flush()
        now = utcnow()
        entry = record_audit(
            self.session,
            WALLET_ENTITY,
            wallet.id,
            "update",
            before,
            _wallet_snapshot(wallet),
            reason=reason,
        )
        # El valor anterior queda bloqueado desde este momento.
        entry.blocked_until = block_until(now)
        self.session.flush()
        return self._wallet_view(wallet)

    def deactivate_wallet(
        self, wallet_id: int, *, confirm: bool = False, reason: str = ""
    ) -> dict[str, Any]:
        """Baja lógica con confirmación; bloquea la cartera y sus filas de auditoría."""
        if not confirm:
            raise DomainError("La baja exige confirmación explícita", code="CONFIRMACION_REQUERIDA")
        wallet = self._active_wallet(wallet_id)
        now = utcnow()
        until = block_until(now)
        before = _wallet_snapshot(wallet)
        wallet.is_active = False
        wallet.deactivated_at = now
        wallet.blocked_until = until
        self.session.flush()
        record_audit(
            self.session,
            WALLET_ENTITY,
            wallet.id,
            "deactivate",
            before,
            _wallet_snapshot(wallet),
            reason=reason,
        )
        self.session.flush()
        rows = self.session.scalars(
            select(AuditLog).where(
                AuditLog.entity_type == WALLET_ENTITY,
                AuditLog.entity_id == str(wallet.id),
            )
        ).all()
        for row in rows:
            if row.blocked_until is None or row.blocked_until < until:
                row.blocked_until = until
        self.session.flush()
        return {"id": wallet.id, "is_active": False, "blocked_until": until}

    # Bloqueo, puesta a disposición y purga --------------------------------

    def blocked_records_for_authorities(self, authority: str) -> dict[str, Any]:
        """Filas bloqueadas para jueces, Ministerio Fiscal o autoridades competentes.

        Exige indicar la autoridad y deja un registro ``disposicion`` en ``audit_log``. Ninguna
        pantalla ni exportación llama a esta función.
        """
        cleaned = (authority or "").strip()
        if not cleaned:
            raise DomainError(
                "Indique la autoridad que solicita los datos", code="AUTORIDAD_REQUERIDA"
            )
        audit_rows = self.session.scalars(
            select(AuditLog).where(AuditLog.blocked_until.is_not(None)).order_by(AuditLog.id)
        ).all()
        wallets = self.session.scalars(
            select(Wallet)
            .where(Wallet.is_active.is_(False), Wallet.blocked_until.is_not(None))
            .order_by(Wallet.id)
        ).all()
        result = {
            "audit_rows": [
                {
                    "id": row.id,
                    "entity_type": row.entity_type,
                    "entity_id": row.entity_id,
                    "action": row.action,
                    "before_json": row.before_json,
                    "after_json": row.after_json,
                    "blocked_until": row.blocked_until,
                }
                for row in audit_rows
            ],
            "wallets": [
                {
                    "id": wallet.id,
                    **_wallet_snapshot(wallet),
                    "blocked_until": wallet.blocked_until,
                }
                for wallet in wallets
            ],
        }
        record_audit(
            self.session,
            "disposicion",
            "wallet",
            "disposicion",
            None,
            {"filas_audit": len(audit_rows), "carteras": len(wallets)},
            reason=cleaned,
        )
        self.session.flush()
        return result

    def purge_expired_blocks(self, now: datetime | None = None) -> dict[str, int]:
        """Destruye lo bloqueado cuyo plazo venció. Solo se ejecuta por llamada explícita.

        Borra las carteras inactivas vencidas con sus redes, tokens, transacciones y
        sincronizaciones, y las filas de ``audit_log`` vencidas. Las operaciones no se tocan.
        Deja un registro ``purge`` por cartera, sin direcciones ni alias.
        """
        reference = now or utcnow()
        wallet_ids = list(
            self.session.scalars(
                select(Wallet.id).where(
                    Wallet.is_active.is_(False),
                    Wallet.blocked_until.is_not(None),
                    Wallet.blocked_until <= reference,
                )
            ).all()
        )
        counts = {
            "wallets": 0,
            "blockchain_transactions": 0,
            "sync_history": 0,
            "wallet_networks": 0,
            "wallet_tokens": 0,
            "transfer_link_legs": 0,
            "audit_rows": 0,
        }
        for wallet_id in wallet_ids:
            tx_ids = select(BlockchainTransaction.id).where(
                BlockchainTransaction.wallet_id == wallet_id
            )
            # Las referencias fiscales a transacciones destruidas se anulan, no se borran.
            self._clear_tax_references(tx_ids)
            # Un enlace no puede conservar una pata sin movimiento: se da de baja y se retiran
            # sus patas antes de borrar la transacción (FK y CHECK one_source).
            counts["transfer_link_legs"] += self._clear_link_legs(tx_ids)
            counts["blockchain_transactions"] += self._delete_count(
                delete(BlockchainTransaction).where(BlockchainTransaction.wallet_id == wallet_id)
            )
            counts["sync_history"] += self._delete_count(
                delete(SyncHistory).where(
                    or_(
                        SyncHistory.target == f"wallet:{wallet_id}",
                        SyncHistory.target.like(f"wallet:{wallet_id}:%"),
                    )
                )
            )
            counts["wallet_networks"] += self._delete_count(
                delete(WalletNetwork).where(WalletNetwork.wallet_id == wallet_id)
            )
            counts["wallet_tokens"] += self._delete_count(
                delete(WalletToken).where(WalletToken.wallet_id == wallet_id)
            )
            counts["wallets"] += self._delete_count(delete(Wallet).where(Wallet.id == wallet_id))

        counts["audit_rows"] = self._delete_count(
            delete(AuditLog).where(
                AuditLog.blocked_until.is_not(None), AuditLog.blocked_until <= reference
            )
        )
        for wallet_id in wallet_ids:
            record_audit(
                self.session,
                WALLET_ENTITY,
                wallet_id,
                "purge",
                None,
                None,
                reason=PURGE_REASON,
            )
        self.session.flush()
        return counts

    # Auxiliares -------------------------------------------------------------

    def _active_wallet(self, wallet_id: int) -> Wallet:
        wallet = self.session.get(Wallet, wallet_id)
        if wallet is None or not wallet.is_active:
            raise NotFoundError(f"Cartera {wallet_id} no encontrada", code="CARTERA_NO_ENCONTRADA")
        return wallet

    def _validate_address(self, raw: str) -> tuple[str, str]:
        try:
            return normalize_evm_address(raw)
        except ValueError as exc:
            raise DomainError(str(exc), code="DIRECCION_NO_VALIDA") from exc

    def _resolve_tokens(self, tokens: list[Any], networks: list[int]) -> list[Token]:
        """Valida cada token contra el catálogo activo y su red, y devuelve las filas."""
        resolved: dict[int, Token] = {}
        for item in tokens:
            if item.chain_id not in networks:
                raise DomainError(
                    f"El token pertenece a una red que no está en la cartera: chain_id={item.chain_id}",
                    code="TOKEN_FUERA_DE_RED",
                )
            try:
                _, checksum = normalize_evm_address(item.contract_address)
                row = catalog.get_token(self.session, item.chain_id, checksum)
                validate_contract(row, item.chain_id, item.contract_address)
            except ValueError as exc:
                raise DomainError(
                    f"Token no registrado para chain_id={item.chain_id}",
                    code="TOKEN_NO_REGISTRADO",
                ) from exc
            token = ensure_chain_token(self.session, item.chain_id, item.contract_address)
            resolved[token.id] = token
        return list(resolved.values())

    def _sync_networks(self, wallet: Wallet, networks: list[int]) -> None:
        """Deja solo las redes indicadas sin recrear las que se conservan."""
        wanted = set(networks)
        for row in list(wallet.networks):
            if row.chain_id not in wanted:
                wallet.networks.remove(row)
        present = {row.chain_id for row in wallet.networks}
        for chain_id in networks:
            if chain_id not in present:
                wallet.networks.append(WalletNetwork(chain_id=chain_id))

    def _sync_tokens(self, wallet: Wallet, tokens: list[Token]) -> None:
        """Deja solo los tokens indicados sin recrear los que se conservan."""
        wanted = {token.id for token in tokens}
        for row in list(wallet.tokens):
            if row.token_id not in wanted:
                wallet.tokens.remove(row)
        present = {row.token_id for row in wallet.tokens}
        for token in tokens:
            if token.id not in present:
                wallet.tokens.append(WalletToken(token_id=token.id))

    def _clear_tax_references(self, tx_ids: Any) -> None:
        self.session.execute(
            update(TaxLot)
            .where(TaxLot.source_blockchain_tx_id.in_(tx_ids))
            .values(source_blockchain_tx_id=None)
        )
        self.session.execute(
            update(TaxEvent)
            .where(TaxEvent.disposal_blockchain_tx_id.in_(tx_ids))
            .values(disposal_blockchain_tx_id=None)
        )

    def _clear_link_legs(self, tx_ids: Any) -> int:
        """Da de baja los enlaces afectados y elimina sus patas antes de purgar la cartera."""
        legs = list(
            self.session.scalars(
                select(TransferLinkLeg).where(TransferLinkLeg.blockchain_transaction_id.in_(tx_ids))
            ).all()
        )
        if not legs:
            return 0
        link_ids = {leg.link_id for leg in legs}
        now = utcnow()
        for link in self.session.scalars(
            select(TransferLink).where(TransferLink.id.in_(link_ids))
        ).all():
            if not link.is_active:
                continue
            before = {
                "link_date": link.link_date,
                "is_active": link.is_active,
                "deactivated_at": link.deactivated_at,
            }
            link.is_active = False
            link.deactivated_at = now
            link.updated_at = now
            after = {
                "link_date": link.link_date,
                "is_active": link.is_active,
                "deactivated_at": link.deactivated_at,
            }
            record_audit(
                self.session,
                "transfer_link",
                str(link.id),
                "deactivate",
                before,
                after,
                reason="Baja por purga de cartera",
            )
        for leg in legs:
            self.session.delete(leg)
        self.session.flush()
        return len(legs)

    def _delete_count(self, statement: Any) -> int:
        result = self.session.execute(statement)
        return int(result.rowcount or 0)

    def _wallet_view(self, wallet: Wallet) -> dict[str, Any]:
        return {
            "id": wallet.id,
            "alias": wallet.alias,
            "address": wallet.address,
            "display_address": wallet.display_address,
            "networks": [
                {"chain_id": n.chain_id, "name": _network_name(self.session, n.chain_id)}
                for n in sorted(wallet.networks, key=lambda n: n.chain_id)
            ],
            "tokens": [
                {
                    "chain_id": t.token.chain_id,
                    "network": _network_name(self.session, t.token.chain_id),
                    "contract_address": t.token.contract_address,
                    "asset_code": t.token.asset.code if t.token.asset else None,
                }
                for t in sorted(wallet.tokens, key=lambda t: t.token.contract_address)
            ],
        }


__all__ = [
    "BLOCK_YEARS",
    "WalletRegistryService",
    "block_until",
]
