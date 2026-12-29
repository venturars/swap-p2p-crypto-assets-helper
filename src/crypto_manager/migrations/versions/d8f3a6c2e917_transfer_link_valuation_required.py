"""Enlaces siempre valorados: retira valuation_status y hace obligatorias las columnas de valoración

Revision ID: d8f3a6c2e917
Revises: a4c9e1f7b230
Create Date: 2026-12-29

Antes del cambio de nulabilidad rellena los movimientos en EUR sin tipo: ``fx_rate_eur_usd`` 1,
``fx_source`` ``eur`` y ``fx_rate_date`` con la fecha local del movimiento de origen en
Europe/Madrid (fecha contable en banco, fecha de efectivo y fecha del bloque en on-chain).

En ``transfer_link_legs`` retira ``valuation_status`` con sus restricciones
``valuation_status_valid`` y ``ok_has_eur_value``, y deja obligatorias ``eur_value``,
``fx_rate_eur_usd``, ``fx_rate_date`` y ``fx_source``. ``fx_provider`` sigue admitiendo nulo.

No borra filas ni cambia sus ids. Si queda algún movimiento sin valoración tras el relleno, la
migración se detiene sin cambiar el esquema: no inventa valores para las stablecoin.

La bajada vuelve a añadir ``valuation_status`` con valor ``ok`` y relaja la nulabilidad. No
recupera los estados retirados.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from alembic import op

revision: str = "d8f3a6c2e917"
down_revision: str | None = "a4c9e1f7b230"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MADRID = ZoneInfo("Europe/Madrid")


def _fecha_local(valor: object) -> str:
    """Fecha local en Europe/Madrid de un valor de origen: ``date`` textual o ISO UTC con Z."""
    texto = str(valor)
    if len(texto) == 10:
        return texto
    instante = datetime.fromisoformat(texto.replace("Z", "+00:00"))
    if instante.tzinfo is None:
        instante = instante.replace(tzinfo=UTC)
    return instante.astimezone(_MADRID).date().isoformat()


def _rellenar_eur_sin_tipo() -> None:
    conn = op.get_bind()
    filas = conn.execute(
        sa.text(
            "SELECT l.id, bt.booking_date, cm.occurred_at, bc.block_timestamp"
            " FROM transfer_link_legs AS l"
            " LEFT JOIN bank_transactions AS bt ON bt.id = l.bank_transaction_id"
            " LEFT JOIN cash_movements AS cm ON cm.id = l.cash_movement_id"
            " LEFT JOIN blockchain_transactions AS bc ON bc.id = l.blockchain_transaction_id"
            " WHERE l.asset_code = 'EUR' AND l.fx_rate_eur_usd IS NULL"
        )
    ).all()
    for leg_id, booking_date, occurred_at, block_timestamp in filas:
        origen = booking_date if booking_date is not None else occurred_at
        if origen is None:
            origen = block_timestamp
        conn.execute(
            sa.text(
                "UPDATE transfer_link_legs SET fx_rate_eur_usd = 1, fx_source = 'eur',"
                " fx_rate_date = :fecha WHERE id = :id"
            ),
            {"fecha": _fecha_local(origen), "id": leg_id},
        )


def _comprobar_valorables() -> None:
    """Se ejecuta antes de escribir: si algún movimiento no puede quedar valorado, no cambia nada."""
    conn = op.get_bind()
    pendientes = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM transfer_link_legs"
            " WHERE eur_value IS NULL"
            " OR (asset_code <> 'EUR' AND (fx_rate_eur_usd IS NULL OR fx_rate_date IS NULL"
            " OR fx_source IS NULL))"
        )
    ).scalar_one()
    if pendientes:
        raise RuntimeError(
            f"Hay {pendientes} movimientos de enlace sin valoración; la migración d8f3a6c2e917"
            " no los inventa. Fija el tipo EUR/USD en el cuaderno de carteras y repite."
        )


def upgrade() -> None:
    _comprobar_valorables()
    _rellenar_eur_sin_tipo()

    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.drop_constraint(op.f("ck_transfer_link_legs_ok_has_eur_value"), type_="check")
        batch.drop_constraint(op.f("ck_transfer_link_legs_valuation_status_valid"), type_="check")
        batch.drop_column("valuation_status")
        batch.alter_column(
            "eur_value",
            existing_type=sa.Numeric(precision=20, scale=2),
            nullable=False,
        )
        batch.alter_column(
            "fx_rate_eur_usd",
            existing_type=sa.Numeric(precision=20, scale=10),
            nullable=False,
        )
        batch.alter_column("fx_rate_date", existing_type=sa.Date(), nullable=False)
        batch.alter_column("fx_source", existing_type=sa.String(length=32), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.alter_column("fx_source", existing_type=sa.String(length=32), nullable=True)
        batch.alter_column("fx_rate_date", existing_type=sa.Date(), nullable=True)
        batch.alter_column(
            "fx_rate_eur_usd",
            existing_type=sa.Numeric(precision=20, scale=10),
            nullable=True,
        )
        batch.alter_column(
            "eur_value",
            existing_type=sa.Numeric(precision=20, scale=2),
            nullable=True,
        )
        batch.add_column(
            sa.Column("valuation_status", sa.String(length=16), nullable=False, server_default="ok")
        )
        batch.create_check_constraint(
            op.f("ck_transfer_link_legs_valuation_status_valid"),
            "valuation_status IN ('ok', 'pending')",
        )
        batch.create_check_constraint(
            op.f("ck_transfer_link_legs_ok_has_eur_value"),
            "valuation_status = 'pending' OR eur_value IS NOT NULL",
        )
