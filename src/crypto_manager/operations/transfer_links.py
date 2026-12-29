"""Enlaces de transferencia: una entrada completa y una salida completa, con nota.

Todo enlace queda valorado al guardarse (RF-45): el servicio valida, valora con
``accounting.valuation`` antes de escribir y audita cada alta, corrección y baja.
La nota no entra en la auditoría ni en los errores: la auditoría guarda ``notes_changed``.
La lectura (candidatos, enlaces) usa solo la base local. La sesión la abre quien llama.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.valuation import (
    LegValuation,
    usd_stablecoin_codes,
    value_leg,
)
from crypto_manager.config import get_settings
from crypto_manager.config.constants import ASSET_EUR
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    BankTransaction,
    BlockchainTransaction,
    CashMovement,
    TransferLink,
    TransferLinkLeg,
    Wallet,
)
from crypto_manager.models.types import as_utc, to_madrid, utcnow
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    LinkLegInput,
    TransferLinkCreate,
    TransferLinkFilter,
)
from crypto_manager.repositories.audit import record_audit

_CENT = Decimal("0.01")
_SIDES = ("incoming", "outgoing")
_NOTE_MAX = 500
_LEG_COLUMN = {
    "bank": "bank_transaction_id",
    "cash": "cash_movement_id",
    "chain": "blockchain_transaction_id",
}
# Identificadores personales que no pueden ir en una nota: NIF, DNI, NIE e IBAN español.
_PERSONAL_ID = re.compile(
    r"\b(?:\d{8}[A-Z]|[XYZ]\d{7}[A-Z]|[A-HJNP-TVW]\d{7}[A-Z]|\d{9})\b"
    r"|\bES\d{2}(?:\s?\d{4}){5}\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _Source:
    """Datos del movimiento de origen que necesita la valoración y las reglas."""

    kind: str
    source_id: int
    direction: str
    local_date: date
    asset_code: str
    total: Decimal
    eligible: bool
    wallet_inactive: bool
    label: str


def check_notes(raw: str | None) -> str:
    """Nota normalizada, vacía si no hay texto; rechaza un identificador personal o más de 500."""
    text = (raw or "").strip()
    if len(text) > _NOTE_MAX:
        raise DomainError("La nota supera los 500 caracteres", code="NOTA_NO_VALIDA")
    if _PERSONAL_ID.search(text):
        raise DomainError("La nota no admite NIF, DNI, NIE ni IBAN", code="NOTA_NO_VALIDA")
    return text


def _local_date(value: Any) -> date:
    """Fecha local de Europe/Madrid de un instante; las fechas de banco ya son locales."""
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    return to_madrid(as_utc(value)).date()


def _load_source(session: Session, kind: str, source_id: int) -> _Source:
    """Carga el movimiento de origen completo y calcula si es elegible para enlazarse."""
    if kind == "bank":
        tx = session.get(BankTransaction, source_id)
        if tx is None:
            raise NotFoundError("Movimiento bancario no encontrado")
        eligible = tx.status == "completed" and not tx.is_duplicate and tx.currency == ASSET_EUR
        return _Source(
            kind=kind,
            source_id=tx.id,
            direction=tx.direction,
            local_date=tx.booking_date,
            asset_code=ASSET_EUR,
            total=abs(Decimal(tx.amount_eur)),
            eligible=eligible,
            wallet_inactive=False,
            label=f"movimiento bancario {tx.id} ({tx.booking_date.isoformat()})",
        )
    if kind == "cash":
        mov = session.get(CashMovement, source_id)
        if mov is None:
            raise NotFoundError("Movimiento de efectivo no encontrado")
        return _Source(
            kind=kind,
            source_id=mov.id,
            direction=mov.direction,
            local_date=_local_date(mov.occurred_at),
            asset_code=ASSET_EUR,
            total=Decimal(mov.amount_eur),
            eligible=True,
            wallet_inactive=False,
            label=f"movimiento de efectivo {mov.id}",
        )
    if kind == "chain":
        tx = session.get(BlockchainTransaction, source_id)
        if tx is None:
            raise NotFoundError("Movimiento on-chain no encontrado")
        wallet_active = bool(tx.wallet.is_active)
        eligible = tx.confirmation_status == "confirmed" and tx.reorged_at is None and wallet_active
        return _Source(
            kind=kind,
            source_id=tx.id,
            direction=tx.direction,
            local_date=_local_date(tx.block_timestamp),
            asset_code=tx.asset.code,
            total=Decimal(tx.amount),
            eligible=eligible,
            wallet_inactive=not wallet_active,
            label=(
                f"movimiento on-chain {tx.id}, red {tx.chain_id}, activo {tx.asset.code}, "
                f"referencia {tx.tx_hash}"
            ),
        )
    raise DomainError("Tipo de movimiento no reconocido", code="MOVIMIENTO_NO_VALIDO")


def _leg_source(leg: TransferLinkLeg) -> tuple[str, int]:
    """Tipo e id del movimiento de este lado."""
    kind = next(k for k, column in _LEG_COLUMN.items() if getattr(leg, column) is not None)
    return kind, getattr(leg, _LEG_COLUMN[kind])


def _linked_sources(session: Session, exclude_link_id: int | None = None) -> set[tuple[str, int]]:
    """Movimientos ya usados por algún enlace activo, sin el enlace excluido."""
    query = (
        select(TransferLinkLeg, TransferLink.id)
        .join(TransferLink, TransferLinkLeg.link_id == TransferLink.id)
        .where(TransferLink.is_active.is_(True))
    )
    used: set[tuple[str, int]] = set()
    for leg, link_id in session.execute(query).all():
        if exclude_link_id is not None and link_id == exclude_link_id:
            continue
        used.add(_leg_source(leg))
    return used


def _snapshot_leg(leg: TransferLinkLeg) -> dict[str, Any]:
    kind, source_id = _leg_source(leg)
    return {
        "side": leg.side,
        "source_kind": kind,
        "source_id": source_id,
        "asset_code": leg.asset_code,
        "eur_value": leg.eur_value,
        "fx_rate_eur_usd": leg.fx_rate_eur_usd,
        "fx_rate_date": leg.fx_rate_date,
        "fx_source": leg.fx_source,
        "fx_provider": leg.fx_provider,
    }


def _snapshot(session: Session, link: TransferLink, notes_changed: bool = False) -> dict[str, Any]:
    """Estado del enlace para auditoría: sin el texto de la nota (RF-39, RNF-06)."""
    legs = _legs(session, link.id)
    return {
        "link_date": link.link_date,
        "is_active": link.is_active,
        "deactivated_at": link.deactivated_at,
        "notes_changed": notes_changed,
        "legs": [_snapshot_leg(leg) for leg in sorted(legs, key=lambda x: x.side)],
    }


def _legs(session: Session, link_id: int) -> list[TransferLinkLeg]:
    return list(
        session.scalars(select(TransferLinkLeg).where(TransferLinkLeg.link_id == link_id)).all()
    )


def _leg_dict(session: Session, leg: TransferLinkLeg) -> dict[str, Any]:
    kind, source_id = _leg_source(leg)
    wallet_inactive = False
    if leg.blockchain_transaction is not None:
        wallet_inactive = not leg.blockchain_transaction.wallet.is_active
    return {
        "side": leg.side,
        "source_kind": kind,
        "source_id": source_id,
        "asset_code": leg.asset_code,
        "amount": _load_source(session, kind, source_id).total,
        "eur_value": leg.eur_value,
        "fx_rate_eur_usd": leg.fx_rate_eur_usd,
        "fx_rate_date": leg.fx_rate_date,
        "fx_source": leg.fx_source,
        "fx_provider": leg.fx_provider,
        "wallet_inactive": wallet_inactive,
    }


def _link_dict(session: Session, link: TransferLink) -> dict[str, Any]:
    """Serializa un enlace con su nota, beneficio y estado a partir de lo guardado."""
    legs = sorted(_legs(session, link.id), key=lambda x: x.side)
    leg_rows = [_leg_dict(session, leg) for leg in legs]
    by_side = {leg.side: leg for leg in legs}
    incoming = by_side.get("incoming")
    outgoing = by_side.get("outgoing")
    profit: Decimal | None = None
    if incoming is not None and outgoing is not None:
        profit = (Decimal(incoming.eur_value) - Decimal(outgoing.eur_value)).quantize(_CENT)
    return {
        "id": link.id,
        "notes": link.notes,
        "link_date": link.link_date,
        "is_active": link.is_active,
        "deactivated_at": link.deactivated_at,
        "eur_in": incoming.eur_value if incoming and incoming.eur_value is not None else None,
        "eur_out": outgoing.eur_value if outgoing and outgoing.eur_value is not None else None,
        "profit_eur": profit,
        # Todo enlace está valorado (RF-45): el estado no admite «pendiente». La baja y la cartera
        # inactiva se pintan a partir de ``is_active`` y ``wallet_inactive``.
        "status": "ok",
        "legs": leg_rows,
        "wallet_inactive": any(row["wallet_inactive"] for row in leg_rows),
    }


class TransferLinkService:
    """Alta, corrección, baja y consulta de enlaces de transferencia con auditoría."""

    def __init__(self, session: Session, settings: Settings | None = None) -> None:
        self.session = session
        self.settings = settings or get_settings()

    # ----- candidatos -------------------------------------------------------------------

    def list_candidates(self, side: Literal["incoming", "outgoing"]) -> list[dict[str, Any]]:
        """Movimientos elegibles del sentido pedido que no están en un enlace activo.

        Ofrece EUR y stablecoins USD configuradas completados y sin enlazar. No mira el tipo: el
        alta lo comprueba contra la fuente (con red) o contra el manual (RF-46, RF-50).
        """
        if side not in _SIDES:
            raise DomainError("El lado debe ser incoming u outgoing", code="MOVIMIENTO_NO_VALIDO")
        used = _linked_sources(self.session)
        stablecoins = usd_stablecoin_codes(self.session, self.settings)
        rows: list[_Source] = []
        for tx in self.session.scalars(
            select(BankTransaction).where(
                BankTransaction.status == "completed",
                BankTransaction.is_duplicate.is_(False),
                BankTransaction.currency == ASSET_EUR,
                BankTransaction.direction == side,
            )
        ).all():
            rows.append(_load_source(self.session, "bank", tx.id))
        for mov in self.session.scalars(
            select(CashMovement).where(CashMovement.direction == side)
        ).all():
            rows.append(_load_source(self.session, "cash", mov.id))
        for tx in self.session.scalars(
            select(BlockchainTransaction)
            .join(Wallet, BlockchainTransaction.wallet_id == Wallet.id)
            .where(
                BlockchainTransaction.confirmation_status == "confirmed",
                BlockchainTransaction.reorged_at.is_(None),
                BlockchainTransaction.direction == side,
                Wallet.is_active.is_(True),
            )
        ).all():
            rows.append(_load_source(self.session, "chain", tx.id))

        candidates: list[dict[str, Any]] = []
        for src in rows:
            if not src.eligible or (src.kind, src.source_id) in used:
                continue
            if src.asset_code != ASSET_EUR and src.asset_code not in stablecoins:
                continue
            candidates.append(
                {
                    "source_kind": src.kind,
                    "source_id": src.source_id,
                    "direction": src.direction,
                    "local_date": src.local_date,
                    "asset_code": src.asset_code,
                    "amount": src.total,
                    "wallet_inactive": False,
                }
            )
        candidates.sort(key=lambda c: (c["local_date"], c["source_kind"], c["source_id"]))
        return candidates

    # ----- alta y corrección --------------------------------------------------------------

    def create_link(self, data: TransferLinkCreate, reason: str = "") -> dict[str, Any]:
        """Crea un enlace de dos movimientos completos, lo valora y lo audita."""
        return self._save(None, data, reason or "Alta de enlace de transferencia")

    def update_link(
        self, link_id: int, data: TransferLinkCreate, reason: str = ""
    ) -> dict[str, Any]:
        """Reemplaza los movimientos y la nota; revalora y audita antes y después."""
        return self._save(link_id, data, reason or "Corrección de enlace de transferencia")

    def _save(self, link_id: int | None, data: TransferLinkCreate, reason: str) -> dict[str, Any]:
        link: TransferLink | None = None
        before: dict[str, Any] | None = None
        if link_id is not None:
            link = self._required_link(link_id)
            if not link.is_active:
                raise DomainError("El enlace está dado de baja", code="ENLACE_INACTIVO")
            before = _snapshot(self.session, link)

        if (data.incoming.source_kind, data.incoming.source_id) == (
            data.outgoing.source_kind,
            data.outgoing.source_id,
        ):
            raise DomainError(
                "Los dos movimientos apuntan al mismo movimiento", code="MOVIMIENTO_DUPLICADO"
            )
        incoming_src = self._check_leg(data.incoming, "incoming", link_id)
        outgoing_src = self._check_leg(data.outgoing, "outgoing", link_id)
        notes = check_notes(data.notes)

        values = {
            side: self._value(src)
            for side, src in (("incoming", incoming_src), ("outgoing", outgoing_src))
        }
        link_date = max(incoming_src.local_date, outgoing_src.local_date)
        now = utcnow()
        if link is None:
            notes_changed = bool(notes)
            link = TransferLink(link_date=link_date, notes=notes, is_active=True, updated_at=now)
            self.session.add(link)
            self.session.flush()
        else:
            notes_changed = link.notes != notes
            link.link_date = link_date
            link.notes = notes
            link.updated_at = now

        existing = {leg.side: leg for leg in _legs(self.session, link.id)}
        for side, src in (("incoming", incoming_src), ("outgoing", outgoing_src)):
            self._write_leg(existing.get(side), link, side, src, values[side])
        self.session.flush()

        after = _snapshot(self.session, link, notes_changed=notes_changed)
        if before is not None:
            before["notes_changed"] = False
        action = "create" if before is None else "update"
        record_audit(
            self.session, "transfer_link", str(link.id), action, before, after, reason=reason
        )
        self.session.flush()
        return _link_dict(self.session, link)

    def _value(self, src: _Source) -> LegValuation:
        """Valora un movimiento; el error nombra el movimiento y dónde fijar el tipo (RF-46)."""
        try:
            return value_leg(
                self.session,
                self.settings,
                asset_code=src.asset_code,
                amount=src.total,
                local_date=src.local_date,
            )
        except DomainError as exc:
            raise DomainError(f"{src.label}: {exc.message}", code=exc.code) from exc

    def _write_leg(
        self,
        leg: TransferLinkLeg | None,
        link: TransferLink,
        side: str,
        src: _Source,
        value: LegValuation,
    ) -> None:
        if leg is None:
            leg = TransferLinkLeg(link_id=link.id, side=side)
            self.session.add(leg)
        leg.bank_transaction_id = src.source_id if src.kind == "bank" else None
        leg.cash_movement_id = src.source_id if src.kind == "cash" else None
        leg.blockchain_transaction_id = src.source_id if src.kind == "chain" else None
        leg.asset_code = src.asset_code
        leg.eur_value = value.eur_value
        leg.fx_rate_eur_usd = value.fx_rate_eur_usd
        leg.fx_rate_date = value.fx_rate_date
        leg.fx_source = value.fx_source
        leg.fx_provider = value.fx_provider

    def _required_link(self, link_id: int) -> TransferLink:
        link = self.session.get(TransferLink, link_id)
        if link is None:
            raise NotFoundError("Enlace de transferencia no encontrado")
        return link

    def _check_leg(self, leg: LinkLegInput, side: str, link_id: int | None) -> _Source:
        """Valida un movimiento antes de valorarlo: elegibilidad, sentido y que no esté ya enlazada."""
        src = _load_source(self.session, leg.source_kind, leg.source_id)
        if not src.eligible:
            raise DomainError(
                "El movimiento no es elegible para enlazarse", code="MOVIMIENTO_NO_VALIDO"
            )
        if src.direction != side:
            raise DomainError(
                "La movimiento no corresponde al sentido del movimiento",
                code="MOVIMIENTO_NO_VALIDO",
            )
        if (src.kind, src.source_id) in _linked_sources(self.session, link_id):
            raise DomainError(
                "El movimiento ya está en otro enlace activo", code="MOVIMIENTO_YA_ENLAZADO"
            )
        return src

    # ----- baja y consulta ----------------------------------------------------------------

    def deactivate_link(
        self, link_id: int, *, confirm: bool = False, reason: str = ""
    ) -> dict[str, Any]:
        """Baja lógica del enlace: libera sus movimientos y conserva la fila y su auditoría."""
        if confirm is not True:
            raise DomainError(
                "La baja de un enlace requiere confirmación explícita",
                code="CONFIRMACION_REQUERIDA",
            )
        link = self._required_link(link_id)
        if not link.is_active:
            raise DomainError("El enlace ya está dado de baja", code="ENLACE_INACTIVO")
        before = _snapshot(self.session, link)
        now = utcnow()
        link.is_active = False
        link.deactivated_at = now
        link.updated_at = now
        self.session.flush()
        record_audit(
            self.session,
            "transfer_link",
            str(link.id),
            "deactivate",
            before,
            _snapshot(self.session, link),
            reason=reason or "Baja de enlace de transferencia",
        )
        self.session.flush()
        return _link_dict(self.session, link)

    def get_link(self, link_id: int) -> dict[str, Any]:
        """Un enlace con sus movimientos, nota, beneficio y estado; sin llamadas a la red."""
        return _link_dict(self.session, self._required_link(link_id))

    def list_links(self, filters: TransferLinkFilter | None = None) -> list[dict[str, Any]]:
        """Enlaces activos (o también inactivos) filtrados; sin llamadas a la red."""
        flt = filters or TransferLinkFilter()
        query = select(TransferLink)
        if not flt.include_inactive:
            query = query.where(TransferLink.is_active.is_(True))
        if flt.date_from is not None:
            query = query.where(TransferLink.link_date >= flt.date_from)
        if flt.date_to is not None:
            query = query.where(TransferLink.link_date <= flt.date_to)
        links = self.session.scalars(query.order_by(TransferLink.link_date, TransferLink.id)).all()
        rows = [_link_dict(self.session, link) for link in links]
        return rows
