"""Efectivo: saldo, filtros, resumen, contrato de corrección y fecha de alta en `CashService`."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.models import AuditLog, CashMovement
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementFilter,
    CashMovementUpdate,
)
from crypto_manager.operations.service import CashService


def _alta(
    service: CashService,
    *,
    occurred_at: datetime,
    amount: str,
    direction: str,
    counterparty: str | None = None,
    description: str | None = None,
) -> int:
    movement = service.add_movement(
        CashMovementCreate(
            occurred_at=occurred_at,
            amount_eur=Decimal(amount),
            direction=direction,
            counterparty_reference=counterparty,
            description=description,
        )
    )
    service.session.flush()  # la sesión de pruebas no hace autoflush: el asiento debe escribirse
    return movement.id


def _auditoria(session: Session, mov_id: int) -> list[AuditLog]:
    session.flush()
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "cash_movement", AuditLog.entity_id == str(mov_id))
            .order_by(AuditLog.id)
        ).all()
    )


def _total_movimientos(session: Session) -> int:
    return len(session.scalars(select(CashMovement)).all())


# --- Saldo y resumen ---


def test_saldo_y_resumen_en_decimal(session: Session) -> None:
    # Escenario 1: dos entradas y una salida; todo en Decimal.
    service = CashService(session)
    fecha = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    _alta(service, occurred_at=fecha, amount="100.10", direction="incoming")
    _alta(service, occurred_at=fecha, amount="20.05", direction="incoming")
    _alta(service, occurred_at=fecha, amount="30.00", direction="outgoing")

    assert service.cash_balance() == Decimal("90.15")
    assert isinstance(service.cash_balance(), Decimal)

    resumen = service.summary()
    assert resumen["incoming"] == Decimal("120.15")
    assert resumen["outgoing"] == Decimal("30.00")
    assert resumen["net"] == Decimal("90.15")
    assert resumen["count"] == 3
    assert all(isinstance(resumen[clave], Decimal) for clave in ("incoming", "outgoing", "net"))


def test_saldo_negativo_no_se_bloquea(session: Session) -> None:
    # CB-08: una salida que deja el saldo en negativo se registra.
    service = CashService(session)
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="10.00",
        direction="outgoing",
    )

    assert service.cash_balance() == Decimal("-10.00")
    assert service.summary()["net"] == Decimal("-10.00")
    assert _total_movimientos(session) == 1


def test_sin_movimientos_saldo_y_recuento_cero(session: Session) -> None:
    # CB-07 en el servicio: saldo 0.00 y recuento 0.
    service = CashService(session)

    assert service.cash_balance() == Decimal("0.00")
    assert service.summary() == {
        "incoming": Decimal("0.00"),
        "outgoing": Decimal("0.00"),
        "net": Decimal("0.00"),
        "count": 0,
    }


def test_list_rows_orden_fecha_descendente_y_luego_id(session: Session) -> None:
    service = CashService(session)
    antes = _alta(
        service,
        occurred_at=datetime(2026, 6, 1, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
    )
    primera_mismo_dia = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="2.00",
        direction="incoming",
    )
    segunda_mismo_dia = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="3.00",
        direction="incoming",
    )

    filas = service.list_rows()
    assert [fila["id"] for fila in filas] == [segunda_mismo_dia, primera_mismo_dia, antes]
    assert all(isinstance(fila["amount_eur"], Decimal) for fila in filas)


# --- Filtros ---


def test_filtros_combinados_y_dias_madrid(session: Session) -> None:
    # Escenario 4 y días de Europe/Madrid (UTC+2 en junio).
    service = CashService(session)
    # 2026-06-09 22:30 UTC es 2026-06-10 00:30 en Madrid: entra en el día 10.
    _alta(
        service,
        occurred_at=datetime(2026, 6, 9, 22, 30, tzinfo=UTC),
        amount="5.00",
        direction="outgoing",
        description="Cena en Ejemplo",
    )
    # 2026-06-10 21:59 UTC es 23:59 del día 10 en Madrid.
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 21, 59, tzinfo=UTC),
        amount="7.00",
        direction="outgoing",
        description="Cena en Ejemplo",
    )
    # 2026-06-10 22:00 UTC es 00:00 del día 11 en Madrid: queda fuera del día 10.
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 22, 0, tzinfo=UTC),
        amount="9.00",
        direction="outgoing",
        description="Cena en Ejemplo",
    )
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="11.00",
        direction="incoming",
        description="Cena en Ejemplo",
    )
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="13.00",
        direction="outgoing",
        description="Otro gasto",
    )

    filtro = CashMovementFilter(
        direction="outgoing",
        text="cena",
        date_from=date(2026, 6, 10),
        date_to=date(2026, 6, 10),
    )
    filas = service.list_rows(filtro)
    assert [fila["amount_eur"] for fila in filas] == [Decimal("7.00"), Decimal("5.00")]
    assert service.summary(filtro)["outgoing"] == Decimal("12.00")
    assert service.summary(filtro)["count"] == 2

    sin_criterios = CashMovementFilter(text="   ")
    assert sin_criterios.text is None
    assert len(service.list_rows(sin_criterios)) == 5
    assert len(service.list_rows(None)) == 5


def test_rango_invertido_falla_sin_resultados(session: Session) -> None:
    # Escenario 5: fecha «desde» posterior a «hasta» lanza error antes de consultar.
    service = CashService(session)
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
    )
    filtro = CashMovementFilter(date_from=date(2026, 6, 11), date_to=date(2026, 6, 10))

    with pytest.raises(DomainError) as error:
        service.list_rows(filtro)
    assert error.value.code == "FILTRO_NO_VALIDO"
    with pytest.raises(DomainError) as error:
        service.summary(filtro)
    assert error.value.code == "FILTRO_NO_VALIDO"


def test_texto_con_comodines_se_busca_literal(session: Session) -> None:
    # CB-05: %, _ y \ se buscan tal cual.
    service = CashService(session)
    fecha = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    _alta(service, occurred_at=fecha, amount="1.00", direction="incoming", description="Pago 100%")
    _alta(service, occurred_at=fecha, amount="2.00", direction="incoming", description="Pago 1000")
    _alta(service, occurred_at=fecha, amount="3.00", direction="incoming", description="Pago_x")
    _alta(service, occurred_at=fecha, amount="4.00", direction="incoming", description="Pago xx")
    _alta(service, occurred_at=fecha, amount="5.00", direction="incoming", description="A\\B")
    _alta(service, occurred_at=fecha, amount="6.00", direction="incoming", description="AB")

    def _descripciones(texto: str) -> list[str]:
        return [fila["description"] for fila in service.list_rows(CashMovementFilter(text=texto))]

    assert _descripciones("%") == ["Pago 100%"]
    assert _descripciones("_") == ["Pago_x"]
    assert _descripciones("\\") == ["A\\B"]
    assert _descripciones("pago") == ["Pago xx", "Pago_x", "Pago 1000", "Pago 100%"]


def test_texto_busca_en_referencia_y_descripcion(session: Session) -> None:
    # RF-03 revisado: la búsqueda de texto no mira recibo ni notas, que ya no existen.
    service = CashService(session)
    fecha = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    _alta(service, occurred_at=fecha, amount="1.00", direction="incoming", counterparty="Ana")
    _alta(service, occurred_at=fecha, amount="2.00", direction="incoming", description="Ana")
    _alta(service, occurred_at=fecha, amount="4.00", direction="incoming", counterparty="Luis")

    assert len(service.list_rows(CashMovementFilter(text="ana"))) == 2


def test_cash_movement_sin_recibo_ni_notas(session: Session) -> None:
    # RF-10: el detalle y la lista del servicio no devuelven recibo ni notas.
    service = CashService(session)
    mov_id = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
        counterparty="Ana",
    )

    detalle = service.get_movement(mov_id)
    fila = service.list_rows()[0]
    for registro in (detalle, fila):
        assert "receipt_number" not in registro
        assert "notes" not in registro
    assert detalle["counterparty_reference"] == "Ana"


# --- Alta, corrección y auditoría ---


def test_correccion_audita_before_y_after(session: Session) -> None:
    # Escenario 3: la corrección deja un update con before y after; el create sigue.
    service = CashService(session)
    mov_id = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="50.00",
        direction="incoming",
    )

    service.update_movement(
        mov_id,
        CashMovementUpdate(amount_eur=Decimal("55.00")),
        "Importe mal introducido",
    )

    assert service.cash_balance() == Decimal("55.00")
    entradas = _auditoria(session, mov_id)
    assert [entrada.action for entrada in entradas] == ["create", "update"]
    actualizacion = entradas[-1]
    assert Decimal(str(actualizacion.before_json["amount_eur"])) == Decimal("50.00")
    assert Decimal(str(actualizacion.after_json["amount_eur"])) == Decimal("55.00")
    assert actualizacion.reason == "Importe mal introducido"


def test_correccion_rechaza_campos_obligatorios_vacios(session: Session) -> None:
    # CB-03: fecha, importe y sentido no pueden quedar vacíos; la fila no cambia.
    service = CashService(session)
    mov_id = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="50.00",
        direction="incoming",
        description="Original",
    )

    for campo in ("occurred_at", "amount_eur", "direction"):
        with pytest.raises(ValidationError, match="no puede quedar vacío"):
            CashMovementUpdate(**{campo: None})

    # Un campo omitido se conserva: solo cambia la descripción.
    service.update_movement(mov_id, CashMovementUpdate(description="Nueva"), "Texto")
    fila = service.get_movement(mov_id)
    assert fila["amount_eur"] == Decimal("50.00")
    assert fila["direction"] == "incoming"
    assert fila["description"] == "Nueva"


def test_importe_invalido_no_escribe(session: Session) -> None:
    # CB-01: importe vacío, no numérico, cero, negativo o float; no llega a la base.
    for valor in ("", "abc", "0", "-1"):
        with pytest.raises(ValidationError):
            CashMovementCreate(
                occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
                amount_eur=valor,  # type: ignore[arg-type]
                direction="incoming",
            )
    with pytest.raises(ValidationError, match="no se admiten floats"):
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
            amount_eur=10.5,  # type: ignore[arg-type]
            direction="incoming",
        )
    assert _total_movimientos(session) == 0


def test_longitud_maxima_de_referencia(session: Session) -> None:
    # CB-04: la referencia se rechaza por longitud, sin truncar.
    fecha = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    referencia_limite = "R" * 255

    alta = CashMovementCreate(
        occurred_at=fecha,
        amount_eur=Decimal("1.00"),
        direction="incoming",
        counterparty_reference=referencia_limite,
    )
    assert alta.counterparty_reference == referencia_limite

    with pytest.raises(ValidationError):
        CashMovementCreate(
            occurred_at=fecha,
            amount_eur=Decimal("1.00"),
            direction="incoming",
            counterparty_reference="R" * 256,
        )
    with pytest.raises(ValidationError):
        CashMovementUpdate(counterparty_reference="R" * 256)


def test_recibo_y_notas_se_rechazan_en_alta_y_correccion(session: Session) -> None:
    # CB-12 y RF-10: el esquema rechaza recibo y notas, que los movimientos ya no tienen.
    fecha = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    with pytest.raises(ValidationError):
        CashMovementCreate(
            occurred_at=fecha,
            amount_eur=Decimal("1.00"),
            direction="incoming",
            receipt_number="REC-1",
        )
    with pytest.raises(ValidationError):
        CashMovementCreate(
            occurred_at=fecha,
            amount_eur=Decimal("1.00"),
            direction="incoming",
            notes="nota",
        )
    with pytest.raises(ValidationError):
        CashMovementUpdate(receipt_number="REC-1")
    with pytest.raises(ValidationError):
        CashMovementUpdate(notes="nota")
    assert _total_movimientos(session) == 0


def test_movimiento_inexistente_no_cambia_nada(session: Session) -> None:
    # CB-06: consultar o corregir un movimiento inexistente no escribe nada.
    service = CashService(session)
    _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
    )
    antes = len(session.scalars(select(AuditLog)).all())

    with pytest.raises(NotFoundError):
        service.get_movement(9999)
    with pytest.raises(NotFoundError):
        service.update_movement(9999, CashMovementUpdate(amount_eur=Decimal("2.00")), "x")

    assert len(session.scalars(select(AuditLog)).all()) == antes
    assert _total_movimientos(session) == 1
    assert service.cash_balance() == Decimal("1.00")


# --- Ficha y fecha de alta ---


def test_get_movement_lee_alta_de_auditoria(session: Session) -> None:
    # RF-07: la fecha de alta es la del asiento create de audit_log.
    service = CashService(session)
    mov_id = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="12.30",
        direction="outgoing",
        counterparty="Ferretería Ejemplo",
    )
    alta = _auditoria(session, mov_id)[0]
    alta.created_at = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    session.flush()

    ficha = service.get_movement(mov_id)

    assert ficha["created_at"] == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert ficha["amount_eur"] == Decimal("12.30")
    assert ficha["counterparty_reference"] == "Ferretería Ejemplo"
    assert ficha["updated_at"] is not None


def test_get_movement_sin_asiento_de_alta_devuelve_none(session: Session) -> None:
    service = CashService(session)
    mov_id = _alta(
        service,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="12.30",
        direction="incoming",
    )
    session.execute(AuditLog.__table__.delete())
    session.flush()

    assert service.get_movement(mov_id)["created_at"] is None
