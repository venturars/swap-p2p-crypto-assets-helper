"""Migración que retira recibo y notas de los movimientos de efectivo (RNF-10, RNF-18, CB-11, CB-13).

Las bases son SQLite temporales de la fixture ``settings``; ninguna prueba toca ``data/app.db``.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from crypto_manager.config.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "b1d9f4e6a720"
HEAD = "c5a2e8d1f473"
RETIRADAS = {"receipt_number", "notes"}


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _engine(settings: Settings) -> sa.Engine:
    return sa.create_engine(settings.database_url)


def _columnas(engine: sa.Engine) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns("cash_movements")}


def _version(engine: sa.Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


def _sembrar(settings: Settings) -> None:
    """Base en la revisión anterior con dos movimientos y asientos de auditoría."""
    command.upgrade(_config(), PREVIA)
    eng = _engine(settings)
    try:
        with eng.begin() as conn:
            for mov_id, amount, direction, receipt, notes in (
                (1, "100.10", "incoming", "R-100", "nota uno"),
                (2, "30.00", "outgoing", None, None),
            ):
                conn.execute(
                    sa.text(
                        "INSERT INTO cash_movements (id, occurred_at, amount_eur, direction,"
                        " counterparty_reference, description, receipt_number, notes,"
                        " updated_at, created_at)"
                        " VALUES (:id, '2026-06-10T00:00:00Z', :amount, :direction, 'Ana',"
                        " 'Descripción', :receipt, :notes, '2026-06-10T00:00:00Z',"
                        " '2026-06-10T00:00:00Z')"
                    ),
                    {
                        "id": mov_id,
                        "amount": amount,
                        "direction": direction,
                        "receipt": receipt,
                        "notes": notes,
                    },
                )
            asientos = [
                (
                    "cash_movement",
                    "1",
                    "create",
                    None,
                    json.dumps(
                        {
                            "amount_eur": "100.10",
                            "direction": "incoming",
                            "receipt_number": "R-100",
                            "notes": "nota uno",
                        }
                    ),
                ),
                (
                    "cash_movement",
                    "1",
                    "update",
                    json.dumps(
                        {
                            "amount_eur": "100.10",
                            "direction": "incoming",
                            "receipt_number": "R-100",
                            "notes": "nota uno",
                        }
                    ),
                    json.dumps(
                        {
                            "amount_eur": "110.10",
                            "direction": "incoming",
                            "receipt_number": "R-100",
                            "notes": "nota dos",
                        }
                    ),
                ),
                (
                    "cash_movement",
                    "2",
                    "create",
                    None,
                    json.dumps({"amount_eur": "30.00", "direction": "outgoing"}),
                ),
                (
                    "operation",
                    "op-1",
                    "update",
                    json.dumps({"notes": "nota de operación"}),
                    json.dumps({"notes": "nota de operación 2"}),
                ),
            ]
            for tipo, entidad, accion, antes, despues in asientos:
                conn.execute(
                    sa.text(
                        "INSERT INTO audit_log (entity_type, entity_id, action, actor,"
                        " before_json, after_json, reason, created_at)"
                        " VALUES (:tipo, :entidad, :accion, 'local_user', :antes, :despues,"
                        " 'Siembra', '2026-06-10T00:00:00Z')"
                    ),
                    {
                        "tipo": tipo,
                        "entidad": entidad,
                        "accion": accion,
                        "antes": antes,
                        "despues": despues,
                    },
                )
    finally:
        eng.dispose()


def _filas_auditoria(eng: sa.Engine, where: str = "1 = 1") -> list[tuple[Any, ...]]:
    with eng.connect() as conn:
        return [
            tuple(r)
            for r in conn.execute(
                sa.text(
                    "SELECT entity_type, entity_id, action, actor, before_json, after_json,"
                    f" reason FROM audit_log WHERE {where} ORDER BY id"
                )
            ).fetchall()
        ]


def test_upgrade_retira_columnas_limpia_auditoria_y_deja_asiento(settings: Settings) -> None:
    _sembrar(settings)
    command.upgrade(_config(), "head")
    eng = _engine(settings)
    try:
        columnas = _columnas(eng)
        assert not (RETIRADAS & columnas)
        assert _version(eng) == HEAD
        with eng.connect() as conn:
            movimientos = conn.execute(
                sa.text("SELECT id, amount_eur, direction, description FROM cash_movements")
            ).fetchall()
        assert [(m[0], Decimal(str(m[1])), m[2], m[3]) for m in movimientos] == [
            (1, Decimal("100.10"), "incoming", "Descripción"),
            (2, Decimal("30.00"), "outgoing", "Descripción"),
        ]

        efectivo = _filas_auditoria(eng, "entity_type = 'cash_movement' AND entity_id <> 'schema'")
        assert len(efectivo) == 3
        for _, _, _, _, antes, despues, _ in efectivo:
            for texto in (antes, despues):
                if texto is not None:
                    assert not (RETIRADAS & set(json.loads(texto)))
        # Las demás claves no cambian.
        assert json.loads(efectivo[1][5]) == {"amount_eur": "110.10", "direction": "incoming"}
        assert json.loads(efectivo[2][5]) == {"amount_eur": "30.00", "direction": "outgoing"}

        operacion = _filas_auditoria(eng, "entity_type = 'operation'")
        assert json.loads(operacion[0][4]) == {"notes": "nota de operación"}
        assert json.loads(operacion[0][5]) == {"notes": "nota de operación 2"}

        purga = _filas_auditoria(eng, "entity_id = 'schema'")
        assert len(purga) == 1
        tipo, entidad, accion, actor, antes, despues, motivo = purga[0]
        assert (tipo, entidad, accion, actor) == (
            "cash_movement",
            "schema",
            "purge_keys",
            "migration",
        )
        assert antes is None
        assert json.loads(despues) == {
            "campos": ["receipt_number", "notes"],
            "asientos_tratados": 2,
        }
        assert "R-100" not in despues and "nota" not in despues
        assert motivo
    finally:
        eng.dispose()


def test_alembic_check_sin_diferencias(settings: Settings) -> None:
    # Escenario 10: tras la migración, el modelo y la base no tienen diferencias.
    command.upgrade(_config(), "head")
    command.check(_config())


def test_downgrade_recrea_columnas_vacias_sin_recuperar_valores(settings: Settings) -> None:
    _sembrar(settings)
    command.upgrade(_config(), "head")
    command.downgrade(_config(), PREVIA)
    eng = _engine(settings)
    try:
        assert RETIRADAS <= _columnas(eng)
        assert _version(eng) == PREVIA
        with eng.connect() as conn:
            valores = conn.execute(
                sa.text("SELECT receipt_number, notes FROM cash_movements ORDER BY id")
            ).fetchall()
        assert [tuple(v) for v in valores] == [(None, None), (None, None)]
        # Las claves limpiadas no vuelven, y el asiento de limpieza permanece.
        efectivo = _filas_auditoria(eng, "entity_type = 'cash_movement' AND entity_id = '1'")
        assert not (RETIRADAS & set(json.loads(efectivo[0][5])))
        assert len(_filas_auditoria(eng, "entity_id = 'schema'")) == 1
    finally:
        eng.dispose()


def test_fallo_de_limpieza_deshace_la_migracion_entera(settings: Settings) -> None:
    # CB-13: un asiento con JSON mal formado hace fallar la limpieza; no queda ninguna columna
    # retirada, ni claves quitadas en asientos anteriores, ni asiento de limpieza.
    _sembrar(settings)
    eng = _engine(settings)
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE audit_log SET after_json = '{no es json'"
                    " WHERE entity_type = 'cash_movement' AND entity_id = '2'"
                    " AND action = 'create'"
                )
            )
    finally:
        eng.dispose()

    with pytest.raises(json.JSONDecodeError):
        command.upgrade(_config(), "head")

    eng = _engine(settings)
    try:
        assert RETIRADAS <= _columnas(eng)
        assert _version(eng) == PREVIA
        primero = _filas_auditoria(eng, "entity_type = 'cash_movement' AND entity_id = '1'")
        assert "receipt_number" in json.loads(primero[0][5])
        assert _filas_auditoria(eng, "entity_id = 'schema'") == []
    finally:
        eng.dispose()
