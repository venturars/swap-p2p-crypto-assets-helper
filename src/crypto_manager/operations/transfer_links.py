"""Enlaces de transferencia: dos patas (entrada y salida), comisión y caja operativa.

El servicio valida, valora con ``accounting.valuation`` y audita cada alta, corrección y baja.
La lectura (candidatos, enlaces) usa solo la base local. La sesión la abre quien llama.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.accounting.valuation import LegValuation, value_leg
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
from crypto_manager.operations.counterparties import (
    CounterpartyCreate,
    CounterpartyService,
    validate_alias,
)
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    LinkLegInput,
    TransferLinkCreate,
    TransferLinkFilter,
)
from crypto_manager.repositories.audit import record_audit

_CENT = Decimal("0.01")
_SIDES = ("incoming", "outgoing")
_LEG_COLUMN = {
    "bank": "bank_transaction_id",
    "cash": "cash_movement_id",
    "chain": "blockchain_transaction_id",
}


@dataclass(frozen=True)
class _Source:
    """Movimiento de origen de una pata: datos que necesita la valoración y las reglas."""

    kind: str
    source_id: int
    direction: str
    local_date: date
    asset_code: str
    total: Decimal
    eligible: bool
    wallet_inactive: bool


def resolve_fee(
    fee_mode: Literal["fixed_eur", "pct_outgoing"],
    fee_value: Decimal,
    outgoing_eur: Decimal | None,
) -> Decimal | None:
    """EUR efectivo de la comisión a céntimos; ``None`` si depende de una pata pendiente."""
    if fee_mode == "fixed_eur":
        if fee_value < 0:
            raise DomainError("La comisión fija no puede ser negativa", code="COMISION_NO_VALIDA")
        return fee_value.quantize(_CENT, rounding=ROUND_HALF_UP)
    if fee_mode == "pct_outgoing":
        if not (Decimal(0) <= fee_value < Decimal(1)):
            raise DomainError(
                "La comisión porcentual debe estar en [0, 1)", code="COMISION_NO_VALIDA"
            )
        if outgoing_eur is None:
            return None
        return (outgoing_eur * fee_value).quantize(_CENT, rounding=ROUND_HALF_UP)
    raise DomainError("Modo de comisión no reconocido", code="COMISION_NO_VALIDA")


def _local_date(value: Any) -> date:
    """Fecha local de Europe/Madrid de un instante; las fechas de banco ya son locales."""
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value
    return to_madrid(as_utc(value)).date()


def _load_source(session: Session, kind: str, source_id: int) -> _Source:
    """Carga el movimiento de origen y calcula si es elegible para enlazarse."""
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
        )
    raise DomainError("Tipo de movimiento no reconocido", code="MOVIMIENTO_NO_VALIDO")


def _linked_map(
    session: Session, exclude_link_id: int | None = None
) -> dict[tuple[str, int], Decimal]:
    """Importe enlazado por movimiento en los enlaces activos, sin el enlace excluido."""
    query = (
        select(TransferLinkLeg, TransferLink.id)
        .join(TransferLink, TransferLinkLeg.link_id == TransferLink.id)
        .where(TransferLink.is_active.is_(True))
    )
    totals: dict[tuple[str, int], Decimal] = {}
    for leg, link_id in session.execute(query).all():
        if exclude_link_id is not None and link_id == exclude_link_id:
            continue
        for kind, column in _LEG_COLUMN.items():
            source_id = getattr(leg, column)
            if source_id is not None:
                key = (kind, source_id)
                totals[key] = totals.get(key, Decimal(0)) + Decimal(leg.amount_linked)
    return totals


def _snapshot_leg(leg: TransferLinkLeg) -> dict[str, Any]:
    kind = next(k for k, column in _LEG_COLUMN.items() if getattr(leg, column) is not None)
    return {
        "side": leg.side,
        "source_kind": kind,
        "source_id": getattr(leg, _LEG_COLUMN[kind]),
        "asset_code": leg.asset_code,
        "amount_linked": leg.amount_linked,
        "valuation_status": leg.valuation_status,
        "eur_value": leg.eur_value,
        "usd_price": leg.usd_price,
        "fx_rate_eur_usd": leg.fx_rate_eur_usd,
        "fx_rate_date": leg.fx_rate_date,
        "fx_source": leg.fx_source,
        "fx_provider": leg.fx_provider,
    }


def _snapshot(session: Session, link: TransferLink) -> dict[str, Any]:
    """Estado del enlace para auditoría: sin NIF ni datos identificativos de la contraparte."""
    legs = _legs(session, link.id)
    return {
        "link_kind": link.link_kind,
        "counterparty_alias": link.counterparty.name if link.counterparty else None,
        "link_date": link.link_date,
        "fee_mode": link.fee_mode,
        "fee_value": link.fee_value,
        "fee_eur": link.fee_eur,
        "is_active": link.is_active,
        "deactivated_at": link.deactivated_at,
        "legs": [_snapshot_leg(leg) for leg in sorted(legs, key=lambda x: x.side)],
    }


def _legs(session: Session, link_id: int) -> list[TransferLinkLeg]:
    return list(
        session.scalars(select(TransferLinkLeg).where(TransferLinkLeg.link_id == link_id)).all()
    )


def _leg_dict(leg: TransferLinkLeg) -> dict[str, Any]:
    kind = next(k for k, column in _LEG_COLUMN.items() if getattr(leg, column) is not None)
    wallet_inactive = False
    if leg.blockchain_transaction is not None:
        wallet_inactive = not leg.blockchain_transaction.wallet.is_active
    return {
        "side": leg.side,
        "source_kind": kind,
        "source_id": getattr(leg, _LEG_COLUMN[kind]),
        "asset_code": leg.asset_code,
        "amount_linked": leg.amount_linked,
        "eur_value": leg.eur_value,
        "valuation_status": leg.valuation_status,
        "usd_price": leg.usd_price,
        "fx_rate_eur_usd": leg.fx_rate_eur_usd,
        "fx_rate_date": leg.fx_rate_date,
        "fx_source": leg.fx_source,
        "fx_provider": leg.fx_provider,
        "wallet_inactive": wallet_inactive,
    }


def _link_dict(session: Session, link: TransferLink) -> dict[str, Any]:
    """Serializa un enlace con comisión, beneficio y estado a partir de lo guardado."""
    legs = sorted(_legs(session, link.id), key=lambda x: x.side)
    leg_rows = [_leg_dict(leg) for leg in legs]
    by_side = {leg.side: leg for leg in legs}
    incoming = by_side.get("incoming")
    outgoing = by_side.get("outgoing")
    pending = (
        any(leg.valuation_status != "ok" for leg in legs)
        or link.fee_eur is None
        or incoming is None
        or outgoing is None
    )
    profit: Decimal | None = None
    if not pending:
        profit = Decimal(incoming.eur_value) - Decimal(outgoing.eur_value) - Decimal(link.fee_eur)
    return {
        "id": link.id,
        "link_kind": link.link_kind,
        "counterparty_alias": link.counterparty.name if link.counterparty else None,
        "link_date": link.link_date,
        "fee_mode": link.fee_mode,
        "fee_value": link.fee_value,
        "fee_eur": link.fee_eur,
        "is_active": link.is_active,
        "deactivated_at": link.deactivated_at,
        "eur_in": incoming.eur_value if incoming and incoming.eur_value is not None else None,
        "eur_out": outgoing.eur_value if outgoing and outgoing.eur_value is not None else None,
        "profit_eur": profit,
        "status": "pendiente" if pending else "ok",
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
        """Movimientos elegibles con importe pendiente mayor que cero, solo de la base local."""
        if side not in _SIDES:
            raise DomainError("El lado debe ser incoming u outgoing", code="PATA_NO_VALIDA")
        linked = _linked_map(self.session)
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
            if not src.eligible:
                continue
            remaining = src.total - linked.get((src.kind, src.source_id), Decimal(0))
            if remaining <= 0:
                continue
            candidates.append(
                {
                    "source_kind": src.kind,
                    "source_id": src.source_id,
                    "direction": src.direction,
                    "local_date": src.local_date,
                    "asset_code": src.asset_code,
                    "total": src.total,
                    "remaining": remaining,
                    "wallet_inactive": False,
                }
            )
        candidates.sort(key=lambda c: (c["local_date"], c["source_kind"], c["source_id"]))
        return candidates

    def remaining_amount(
        self,
        source_kind: str,
        source_id: int,
        exclude_link_id: int | None = None,
    ) -> Decimal:
        """Importe del movimiento menos lo ya enlazado en enlaces activos."""
        src = _load_source(self.session, source_kind, source_id)
        linked = _linked_map(self.session, exclude_link_id)
        return src.total - linked.get((source_kind, source_id), Decimal(0))

    # ----- alta y corrección --------------------------------------------------------------

    def create_link(self, data: TransferLinkCreate, reason: str = "") -> dict[str, Any]:
        """Crea un enlace de dos patas, lo valora y lo audita."""
        return self._save(None, data, reason or "Alta de enlace de transferencia")

    def update_link(
        self, link_id: int, data: TransferLinkCreate, reason: str = ""
    ) -> dict[str, Any]:
        """Reemplaza tipo, alias, comisión, fecha y patas; revalora y audita antes y después."""
        return self._save(link_id, data, reason or "Corrección de enlace de transferencia")

    def _save(self, link_id: int | None, data: TransferLinkCreate, reason: str) -> dict[str, Any]:
        link: TransferLink | None = None
        before: dict[str, Any] | None = None
        if link_id is not None:
            link = self._required_link(link_id)
            if not link.is_active:
                raise DomainError("El enlace está dado de baja", code="ENLACE_INACTIVO")
            before = _snapshot(self.session, link)

        alias = self._alias(data)
        if (data.incoming.source_kind, data.incoming.source_id) == (
            data.outgoing.source_kind,
            data.outgoing.source_id,
        ):
            raise DomainError("Las dos patas apuntan al mismo movimiento", code="PATA_DUPLICADA")
        incoming_src = self._check_leg(data.incoming, "incoming", link_id)
        outgoing_src = self._check_leg(data.outgoing, "outgoing", link_id)
        self._check_fee(data.fee_mode, data.fee_value)

        values = {
            side: value_leg(
                self.session,
                self.settings,
                asset_code=src.asset_code,
                amount=leg.amount,
                local_date=src.local_date,
                manual_fx_rate=leg.manual_fx_rate,
                manual_usd_price=leg.manual_usd_price,
            )
            for side, leg, src in (
                ("incoming", data.incoming, incoming_src),
                ("outgoing", data.outgoing, outgoing_src),
            )
        }
        outgoing_eur = values["outgoing"].eur_value
        fee_eur = resolve_fee(data.fee_mode, data.fee_value, outgoing_eur)
        link_date = data.link_date or max(incoming_src.local_date, outgoing_src.local_date)
        counterparty_id = None
        if alias is not None:
            counterparty_id = (
                CounterpartyService(self.session).register_alias(CounterpartyCreate(alias=alias)).id
            )

        now = utcnow()
        if link is None:
            link = TransferLink(
                link_kind=data.link_kind,
                counterparty_id=counterparty_id,
                link_date=link_date,
                fee_mode=data.fee_mode,
                fee_value=data.fee_value,
                fee_eur=fee_eur,
                is_active=True,
                updated_at=now,
            )
            self.session.add(link)
            self.session.flush()
        else:
            link.link_kind = data.link_kind
            link.counterparty_id = counterparty_id
            link.link_date = link_date
            link.fee_mode = data.fee_mode
            link.fee_value = data.fee_value
            link.fee_eur = fee_eur
            link.updated_at = now

        existing = {leg.side: leg for leg in _legs(self.session, link.id)}
        for side, leg_input, src in (
            ("incoming", data.incoming, incoming_src),
            ("outgoing", data.outgoing, outgoing_src),
        ):
            self._write_leg(existing.get(side), link, side, leg_input, src, values[side])
        self.session.flush()

        after = _snapshot(self.session, link)
        action = "create" if before is None else "update"
        record_audit(
            self.session, "transfer_link", str(link.id), action, before, after, reason=reason
        )
        self.session.flush()
        return _link_dict(self.session, link)

    def _write_leg(
        self,
        leg: TransferLinkLeg | None,
        link: TransferLink,
        side: str,
        leg_input: LinkLegInput,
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
        leg.amount_linked = leg_input.amount
        leg.valuation_status = value.valuation_status
        leg.eur_value = value.eur_value
        leg.usd_price = value.usd_price
        leg.fx_rate_eur_usd = value.fx_rate_eur_usd
        leg.fx_rate_date = value.fx_rate_date
        leg.fx_source = value.fx_source
        leg.fx_provider = value.fx_provider

    def _required_link(self, link_id: int) -> TransferLink:
        link = self.session.get(TransferLink, link_id)
        if link is None:
            raise NotFoundError("Enlace de transferencia no encontrado")
        return link

    def _alias(self, data: TransferLinkCreate) -> str | None:
        raw = (data.counterparty_alias or "").strip() or None
        if data.link_kind == "p2p":
            if raw is None:
                raise DomainError(
                    "Un enlace P2P necesita alias de contraparte", code="CONTRAPARTE_NO_VALIDA"
                )
            return validate_alias(raw)
        if raw is not None:
            raise DomainError(
                "Una transferencia propia no admite alias de contraparte",
                code="CONTRAPARTE_NO_VALIDA",
            )
        return None

    def _check_fee(self, fee_mode: str, fee_value: Decimal) -> None:
        if fee_mode == "pct_outgoing" and not (Decimal(0) <= fee_value < Decimal(1)):
            raise DomainError(
                "La comisión porcentual debe estar en [0, 1)", code="COMISION_NO_VALIDA"
            )

    def _check_leg(self, leg: LinkLegInput, side: str, link_id: int | None) -> _Source:
        """Valida una pata antes de valorarla: elegibilidad, sentido e importe pendiente."""
        src = _load_source(self.session, leg.source_kind, leg.source_id)
        if not src.eligible:
            raise DomainError(
                "El movimiento no es elegible para enlazarse", code="MOVIMIENTO_NO_VALIDO"
            )
        if src.direction != side:
            raise DomainError(
                "La pata no corresponde al sentido del movimiento", code="PATA_NO_VALIDA"
            )
        linked = _linked_map(self.session, link_id).get((src.kind, src.source_id), Decimal(0))
        if leg.amount > src.total - linked:
            raise DomainError(
                "El importe supera el pendiente del movimiento",
                code="IMPORTE_SUPERIOR_PENDIENTE",
            )
        return src

    # ----- baja y consulta ----------------------------------------------------------------

    def deactivate_link(
        self, link_id: int, *, confirm: bool = False, reason: str = ""
    ) -> dict[str, Any]:
        """Baja lógica del enlace: libera sus patas y conserva la fila y su auditoría."""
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
        """Un enlace con sus patas, comisión, beneficio y estado; sin llamadas a la red."""
        return _link_dict(self.session, self._required_link(link_id))

    def list_links(self, filters: TransferLinkFilter | None = None) -> list[dict[str, Any]]:
        """Enlaces activos (o también inactivos) filtrados; sin llamadas a la red."""
        flt = filters or TransferLinkFilter()
        query = select(TransferLink)
        if not flt.include_inactive:
            query = query.where(TransferLink.is_active.is_(True))
        if flt.link_kind is not None:
            query = query.where(TransferLink.link_kind == flt.link_kind)
        if flt.date_from is not None:
            query = query.where(TransferLink.link_date >= flt.date_from)
        if flt.date_to is not None:
            query = query.where(TransferLink.link_date <= flt.date_to)
        links = self.session.scalars(query.order_by(TransferLink.link_date, TransferLink.id)).all()
        rows = [_link_dict(self.session, link) for link in links]
        if flt.only_pending:
            rows = [row for row in rows if row["status"] == "pendiente"]
        return rows
