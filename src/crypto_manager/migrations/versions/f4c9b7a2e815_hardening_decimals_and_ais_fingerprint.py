"""Endurecimiento de decimales exactos y huella AIS estable.

Revision ID: f4c9b7a2e815
Revises: d8f3a6c2e917

Sustituye los CHECK `>= 0` sobre columnas `ExactDecimal` (texto en SQLite) por un patrón
decimal canónico, porque la comparación léxica aceptaba `'abc'` o `'1e-18'` y rechazaba
`'.5'`. Las cantidades fiscales de `tax_lots` y `tax_events` pasan a `ExactDecimal(64)` para
no perder precisión con tokens de 18 decimales. Retira el índice único redundante de
`bank_accounts` y ajusta `ck_transfer_link_legs_fx_rate_positive` a la columna NOT NULL.

Recalcula además la huella de los movimientos AIS ya importados con el algoritmo estable
(sin el índice de posición en el listado) y elimina los duplicados que ese bug pudo crear,
siempre que no tengan referencias en otras tablas.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from json import loads

import sqlalchemy as sa
from alembic import op

revision: str = "f4c9b7a2e815"
down_revision: str | None = "d8f3a6c2e917"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DECIMAL_CONDITIONS = (
    "length({c}) BETWEEN 1 AND 64 AND {c} GLOB '[0-9]*' "
    "AND {c} NOT GLOB '*[^0-9.]*' AND {c} GLOB '*[0-9]' "
    "AND length({c}) - length(replace({c}, '.', '')) <= 1"
)


def _decimal_check(column: str, *, positive: bool = False) -> str:
    canonical = _DECIMAL_CONDITIONS.format(c=column)
    if positive:
        return (
            f"{column} IS NOT NULL AND {canonical}"
            f" AND length(replace(replace({column}, '0', ''), '.', '')) > 0"
        )
    return f"{column} IS NULL OR ({canonical})"


def _ais_fingerprint(account_id: int, tx: dict) -> str:
    """Misma huella estable que `banking.enable_banking._fingerprint`, sin depender del módulo.

    Clave idéntica a la del importador: importe en texto decimal canónico corto (sin exponente,
    «10.5» y «10.50» dan el mismo texto) e identificador `entry_reference` o, cuando falta,
    concepto (remittance unida) y contraparte (acreedor o deudor según la dirección).
    """
    import hashlib
    import json

    raw_amount = tx.get("transaction_amount")
    amount = raw_amount.get("amount") if isinstance(raw_amount, dict) else raw_amount
    try:
        decimal_amount = Decimal("0.00") if amount is None else Decimal(str(amount))
    except (InvalidOperation, ValueError) as exc:
        raise RuntimeError("No se puede recalcular la huella AIS: importe no decimal") from exc
    entry_reference = tx.get("entry_reference")
    indicator = tx.get("credit_debit_indicator")
    body = {
        "provider": "enable_banking",
        "account_id": account_id,
        "entry_reference": entry_reference,
        "booking_date": tx.get("booking_date"),
        "value_date": tx.get("value_date"),
        "amount": format(decimal_amount.normalize(), "f"),
        "indicator": indicator,
    }
    if not entry_reference:
        remittance = tx.get("remittance_information") or []
        creditor = (tx.get("creditor") or {}).get("name")
        debtor = (tx.get("debtor") or {}).get("name")
        body["descripcion"] = " | ".join(str(x) for x in remittance) or None
        body["contraparte"] = creditor if indicator != "CRDT" else debtor
    canonical = json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _recalcular_huellas_ais() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT bt.id, bt.account_id, bt.raw_payload FROM bank_transactions AS bt"
            " JOIN bank_accounts AS ba ON ba.id = bt.account_id"
            " WHERE ba.provider = 'enable_banking' AND bt.raw_payload IS NOT NULL"
            " ORDER BY bt.id"
        )
    ).all()
    vistos: dict[str, int] = {}
    duplicados: list[int] = []
    for tx_id, account_id, raw_payload in rows:
        payload = loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
        fingerprint = _ais_fingerprint(account_id, payload)
        if fingerprint in vistos:
            duplicados.append(tx_id)
            continue
        vistos[fingerprint] = tx_id
        conn.execute(
            sa.text("UPDATE bank_transactions SET fingerprint = :fp WHERE id = :id"),
            {"fp": fingerprint, "id": tx_id},
        )
    for tx_id in duplicados:
        for tabla in ("transfer_link_legs", "payments", "documents"):
            ref = conn.execute(
                sa.text(f"SELECT COUNT(*) FROM {tabla} WHERE bank_transaction_id = :id"),
                {"id": tx_id},
            ).scalar_one()
            if ref:
                raise RuntimeError(
                    f"El movimiento AIS duplicado {tx_id} tiene {ref} referencias en {tabla}; "
                    "resuélvelas antes de aplicar esta migración"
                )
        conn.execute(
            sa.text(
                "DELETE FROM audit_log WHERE entity_type = 'bank_transaction'"
                " AND entity_id = :id"
            ),
            {"id": str(tx_id)},
        )
        conn.execute(sa.text("DELETE FROM bank_transactions WHERE id = :id"), {"id": tx_id})


def _comprobar_decimales_existentes() -> None:
    conn = op.get_bind()
    campos = (
        ("operations", "crypto_amount"),
        ("operations", "fee_crypto"),
        ("blockchain_transactions", "amount"),
        ("tax_lots", "quantity"),
        ("tax_lots", "remaining_quantity"),
        ("tax_events", "quantity"),
    )
    for tabla, columna in campos:
        invalidos = conn.execute(
            sa.text(
                f"SELECT COUNT(*) FROM {tabla}"
                f" WHERE {columna} IS NOT NULL AND NOT ({_decimal_check(columna)})"
            )
        ).scalar_one()
        if invalidos:
            raise RuntimeError(
                f"Hay {invalidos} valores no decimales en {tabla}.{columna}; "
                "la migración no altera datos corruptos"
            )


def upgrade() -> None:
    _comprobar_decimales_existentes()
    _recalcular_huellas_ais()

    with op.batch_alter_table("operations") as batch:
        batch.drop_constraint(op.f("ck_operations_crypto_amount_non_negative"), type_="check")
        batch.drop_constraint(op.f("ck_operations_fee_crypto_non_negative"), type_="check")
        batch.create_check_constraint(
            op.f("ck_operations_crypto_amount_non_negative"), _decimal_check("crypto_amount")
        )
        batch.create_check_constraint(
            op.f("ck_operations_fee_crypto_non_negative"), _decimal_check("fee_crypto")
        )

    with op.batch_alter_table("blockchain_transactions") as batch:
        batch.drop_constraint(op.f("ck_blockchain_transactions_amount_non_negative"), type_="check")
        batch.create_check_constraint(
            op.f("ck_blockchain_transactions_amount_non_negative"), _decimal_check("amount")
        )

    with op.batch_alter_table("tax_lots") as batch:
        batch.alter_column("quantity", existing_type=sa.Numeric(38, 6), type_=sa.String(length=64))
        batch.alter_column(
            "remaining_quantity", existing_type=sa.Numeric(38, 6), type_=sa.String(length=64)
        )
        batch.drop_constraint(op.f("ck_tax_lots_quantity_positive"), type_="check")
        batch.drop_constraint(op.f("ck_tax_lots_remaining_non_negative"), type_="check")
        batch.create_check_constraint(
            op.f("ck_tax_lots_quantity_positive"), _decimal_check("quantity", positive=True)
        )
        batch.create_check_constraint(
            op.f("ck_tax_lots_remaining_non_negative"), _decimal_check("remaining_quantity")
        )

    with op.batch_alter_table("tax_events") as batch:
        batch.alter_column("quantity", existing_type=sa.Numeric(38, 6), type_=sa.String(length=64))
        batch.create_check_constraint(
            op.f("ck_tax_events_quantity_non_negative"), _decimal_check("quantity")
        )

    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.drop_constraint(op.f("ck_transfer_link_legs_fx_rate_positive"), type_="check")
        batch.create_check_constraint(
            op.f("ck_transfer_link_legs_fx_rate_positive"), "fx_rate_eur_usd > 0"
        )

    with op.batch_alter_table("bank_accounts") as batch:
        batch.drop_index(op.f("uq_bank_accounts_provider_external_partial"))


def downgrade() -> None:
    """Recupera los CHECK anteriores y el índice; no reconstruye las huellas AIS con índice."""
    with op.batch_alter_table("bank_accounts") as batch:
        batch.create_index(
            "uq_bank_accounts_provider_external_partial",
            ["provider", "external_account_id"],
            unique=True,
            sqlite_where=sa.text("external_account_id IS NOT NULL"),
        )

    with op.batch_alter_table("transfer_link_legs") as batch:
        batch.drop_constraint(op.f("ck_transfer_link_legs_fx_rate_positive"), type_="check")
        batch.create_check_constraint(
            op.f("ck_transfer_link_legs_fx_rate_positive"),
            "fx_rate_eur_usd IS NULL OR fx_rate_eur_usd > 0",
        )

    with op.batch_alter_table("tax_events") as batch:
        batch.drop_constraint(op.f("ck_tax_events_quantity_non_negative"), type_="check")
        batch.alter_column("quantity", existing_type=sa.String(length=64), type_=sa.Numeric(38, 6))

    with op.batch_alter_table("tax_lots") as batch:
        batch.drop_constraint(op.f("ck_tax_lots_quantity_positive"), type_="check")
        batch.drop_constraint(op.f("ck_tax_lots_remaining_non_negative"), type_="check")
        batch.alter_column("quantity", existing_type=sa.String(length=64), type_=sa.Numeric(38, 6))
        batch.alter_column(
            "remaining_quantity", existing_type=sa.String(length=64), type_=sa.Numeric(38, 6)
        )
        batch.create_check_constraint(op.f("ck_tax_lots_quantity_positive"), "quantity > 0")
        batch.create_check_constraint(
            op.f("ck_tax_lots_remaining_non_negative"), "remaining_quantity >= 0"
        )

    with op.batch_alter_table("blockchain_transactions") as batch:
        batch.drop_constraint(op.f("ck_blockchain_transactions_amount_non_negative"), type_="check")
        batch.create_check_constraint(
            op.f("ck_blockchain_transactions_amount_non_negative"), "amount >= 0"
        )

    with op.batch_alter_table("operations") as batch:
        batch.drop_constraint(op.f("ck_operations_crypto_amount_non_negative"), type_="check")
        batch.drop_constraint(op.f("ck_operations_fee_crypto_non_negative"), type_="check")
        batch.create_check_constraint(
            op.f("ck_operations_crypto_amount_non_negative"),
            "crypto_amount IS NULL OR crypto_amount >= 0",
        )
        batch.create_check_constraint(
            op.f("ck_operations_fee_crypto_non_negative"),
            "fee_crypto IS NULL OR fee_crypto >= 0",
        )
