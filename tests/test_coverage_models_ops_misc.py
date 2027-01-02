"""Cobertura de ramas pendientes en tipos, esquemas, servicios y motores diferidos."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
import requests
from pydantic import ValidationError
from sqlalchemy.orm import Session

from crypto_manager.accounting.fx import FrankfurterFxClient, resolve_commission_pct
from crypto_manager.accounting.prices import quote_change
from crypto_manager.config.settings import Settings
from crypto_manager.documents.service import DocumentService, _sanitize_filename
from crypto_manager.models.types import UTCDateTime, dumps_json, json_serializer
from crypto_manager.operations.errors import DomainError, ExternalError, NotFoundError
from crypto_manager.operations.schemas import (
    CashMovementCreate,
    CashMovementUpdate,
    OperationCreate,
    OperationUpdate,
)
from crypto_manager.operations.service import BankSyncService, CashService, OperationService
from crypto_manager.reconciliation import ReconciliationEngine
from crypto_manager.reports.exporter import _cell, export_rows
from crypto_manager.taxation.engine import TaxEngine

PDF_BYTES = b"%PDF-1.4\ncontenido\n%%EOF\n"


class _TipoAuditoria(Enum):
    """Enumeración mínima para comprobar la serialización de auditoría."""

    COMPRA = "compra"


class _FakeResponse:
    """Respuesta HTTP simulada, sin acceso a red."""

    def __init__(self, payload: dict[str, object]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, object]:
        return self._payload


class _FakeHttp:
    """Cliente HTTP simulado que devuelve un tipo de cambio prefijado."""

    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def get(self, _url: str, *, params: dict[str, str], timeout: int) -> _FakeResponse:
        return _FakeResponse(self.payload)


class _FakeBankProvider:
    """Proveedor bancario simulado para comprobar la fachada de sincronización."""

    def __init__(self, settings: Settings, session: Session) -> None:
        self.settings = settings
        self.session = session
        self.calls: list[tuple[str, object]] = []

    def get_connection_status(self) -> dict[str, object]:
        self.calls.append(("status", None))
        return {"status": "connected"}

    def start_authorization(self) -> dict[str, object]:
        self.calls.append(("authorize", None))
        return {"authorization_url": "http://127.0.0.1:8888/auth"}

    def complete_authorization(self, code: str) -> None:
        self.calls.append(("complete", code))

    def sync_transactions(self, *, strategy: str) -> dict[str, int]:
        self.calls.append(("sync", strategy))
        return {"created": 2}

    def disconnect(self) -> None:
        self.calls.append(("disconnect", None))


def test_utc_datetime_procesa_cadenas_none_y_tipos_invalidos() -> None:
    """UTCDateTime normaliza cadenas ISO y rechaza valores que no sean fecha."""
    tipo = UTCDateTime()
    naive = datetime(2026, 6, 10, 12, 0)

    assert tipo.process_bind_param(None, None) is None
    assert tipo.process_bind_param("2026-06-10T12:00:00Z", None) == "2026-06-10T12:00:00.000000Z"
    assert tipo.process_bind_param(naive, None) == "2026-06-10T12:00:00.000000Z"
    with pytest.raises(TypeError, match="UTCDateTime"):
        tipo.process_bind_param(12345, None)  # type: ignore[arg-type]

    assert tipo.process_result_value(None, None) is None
    assert tipo.process_result_value(naive, None) == datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
    assert tipo.process_result_value("2026-06-10T14:00:00+02:00", None) == datetime(
        2026, 6, 10, 12, 0, tzinfo=UTC
    )


def test_json_serializer_cubre_uuid_enum_conjuntos_bytes_y_fallback() -> None:
    """El serializador de auditoría cubre todos los tipos soportados y el respaldo str."""
    uid = UUID("12345678-1234-5678-1234-567812345678")

    assert json_serializer(uid) == str(uid)
    assert json_serializer(_TipoAuditoria.COMPRA) == "compra"
    assert json_serializer({"b", "a"}) == ["a", "b"]
    assert json_serializer(frozenset({"x"})) == ["x"]
    assert json_serializer(b"\x00\xff") == "00ff"
    assert json_serializer(SimpleNamespace(valor=1)).startswith("namespace(")

    volcado = dumps_json(
        {
            "uuid": uid,
            "enum": _TipoAuditoria.COMPRA,
            "conjunto": {"z"},
            "bytes": b"ab",
            "importe": Decimal("1.20"),
        }
    )
    assert '"uuid": "12345678-1234-5678-1234-567812345678"' in volcado
    assert '"importe": "1.20"' in volcado


def test_schemas_validan_importes_comisiones_y_fechas() -> None:
    """Los esquemas de alta y modificación rechazan importes y comisiones fuera de rango."""
    momento = datetime(2026, 6, 10, 12, 0)

    with pytest.raises(ValidationError, match="mayor que 0"):
        OperationCreate(
            operation_type="buy_crypto_eur", occurred_at=momento, eur_amount=Decimal("0")
        )

    with pytest.raises(ValidationError, match="no puede ser negativo"):
        OperationCreate(
            operation_type="buy_crypto_eur", occurred_at=momento, fee_eur=Decimal("-0.01")
        )
    with pytest.raises(ValidationError, match="no puede ser negativo"):
        OperationUpdate(fee_crypto=Decimal("-0.01"))

    with pytest.raises(ValidationError, match="commission_pct debe estar en"):
        OperationUpdate(commission_pct=Decimal("1"))
    with pytest.raises(ValidationError, match="commission_pct debe estar en"):
        OperationUpdate(commission_pct=Decimal("-0.01"))
    assert OperationUpdate(commission_pct=Decimal("0.05")).commission_pct == Decimal("0.05")

    assert OperationUpdate(occurred_at=None).occurred_at is None
    normalizada = OperationUpdate(occurred_at=momento)
    assert normalizada.occurred_at == datetime(2026, 6, 10, 12, 0, tzinfo=UTC)

    with pytest.raises(ValidationError, match="no se admiten floats"):
        CashMovementUpdate(amount_eur=10.5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="mayor que 0"):
        CashMovementUpdate(amount_eur=Decimal("0"))
    movimiento = CashMovementUpdate(amount_eur=Decimal("12.50"))
    assert movimiento.amount_eur == Decimal("12.50")
    with pytest.raises(ValidationError, match="no puede quedar vacío"):
        CashMovementUpdate(occurred_at=None)
    assert CashMovementUpdate(occurred_at=momento).occurred_at == datetime(
        2026, 6, 10, 12, 0, tzinfo=UTC
    )

    with pytest.raises(ValidationError):
        CashMovementCreate(occurred_at=momento, amount_eur=Decimal("0"), direction="incoming")


def test_domain_error_registra_codigo_explicito() -> None:
    """DomainError conserva el código cuando se suministra y usa el por defecto si no."""
    error = DomainError("Mensaje saneado", code="CODIGO_PERSONALIZADO")
    assert error.message == "Mensaje saneado"
    assert str(error) == "Mensaje saneado"
    assert error.code == "CODIGO_PERSONALIZADO"
    assert NotFoundError("Ausente").code == "NOT_FOUND"


def test_operation_service_get_operation_y_entidad_inexistente(
    services: SimpleNamespace, session: Session
) -> None:
    """get_operation devuelve None sin lanzar y las mutaciones exigen entidades existentes."""
    service = OperationService(session)
    assert service.get_operation("op-inexistente") is None

    creada = service.create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            eur_amount=Decimal("100.00"),
        )
    )
    assert service.get_operation(creada.id) is creada

    with pytest.raises(NotFoundError, match="no encontrado"):
        service.update_operation("op-inexistente", OperationUpdate(status="completed"))


def test_cash_service_list_movements_aplica_todos_los_filtros(
    services: SimpleNamespace, session: Session
) -> None:
    """list_movements filtra por fecha, dirección y operación, por argumento o por diccionario."""
    operacion = OperationService(session).create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            eur_amount=Decimal("100.00"),
        )
    )
    cash: CashService = services.cash
    cash.add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            amount_eur=Decimal("100.00"),
            direction="incoming",
            operation_id=operacion.id,
        )
    )
    cash.add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 12, 9, 0, tzinfo=UTC),
            amount_eur=Decimal("40.00"),
            direction="outgoing",
        )
    )

    assert len(cash.list_movements(date_from=datetime(2026, 6, 11, tzinfo=UTC))) == 1
    assert len(cash.list_movements(date_to=datetime(2026, 6, 11, tzinfo=UTC))) == 1
    assert len(cash.list_movements(direction="incoming")) == 1
    assert len(cash.list_movements(operation_id=operacion.id)) == 1
    assert (
        len(
            cash.list_movements(
                filters={
                    "date_from": datetime(2026, 6, 11, tzinfo=UTC),
                    "direction": "outgoing",
                }
            )
        )
        == 1
    )
    assert len(cash.list_movements()) == 2


def test_bank_sync_service_delega_en_el_proveedor_sin_red(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """La fachada de banca delega estado, autorización, sincronización y desconexión."""
    from crypto_manager.models import BankAccount, BankTransaction, SyncHistory

    account = BankAccount(provider="enable_banking", name="Revolut")
    session.add(account)
    session.flush()
    session.add(
        BankTransaction(
            account_id=account.id,
            booking_date=date.today(),
            amount_eur=Decimal("10.00"),
            fingerprint="tx-reciente-para-ais",
        )
    )
    # La cobertura se mide desde la última sincronización correcta, no desde el movimiento.
    session.add(
        SyncHistory(
            source_type="bank",
            provider="revolut",
            target="extracto.csv",
            status="success",
            finished_at=datetime.now(UTC),
        )
    )
    session.flush()
    monkeypatch.setattr(
        "crypto_manager.banking.enable_banking.EnableBankingProvider", _FakeBankProvider
    )
    facade = BankSyncService(session, settings)
    assert isinstance(facade.provider, _FakeBankProvider)

    assert facade.status() == {"status": "connected"}
    assert facade.start_authorization()["authorization_url"].endswith("/auth")
    assert facade.complete_and_sync("codigo-1", strategy="longest") == {
        "status": {"status": "connected"},
        "sync": {"created": 2},
    }
    facade.disconnect()

    assert facade.provider.calls == [
        ("status", None),
        ("authorize", None),
        ("complete", "codigo-1"),
        ("sync", "longest"),
        ("status", None),
        ("disconnect", None),
    ]


def test_document_service_validaciones_permisos_auditoria_y_listado(
    services: SimpleNamespace,
    settings: Settings,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """El servicio de documentos cubre nombres inválidos, fallos de chmod y de auditoría."""
    document_service: DocumentService = services.documents

    with pytest.raises(DomainError, match="inválido"):
        _sanitize_filename("")
    with pytest.raises(DomainError, match="inválido"):
        _sanitize_filename("fichero\x00.pdf")
    with pytest.raises(DomainError, match="inválido"):
        _sanitize_filename("   ")

    def _chmod_sin_permisos(_self: Path, _mode: int) -> None:
        raise OSError("chmod no soportado")

    monkeypatch.setattr(Path, "chmod", _chmod_sin_permisos)
    permitido = document_service.upload(PDF_BYTES, "permisos.pdf")
    assert (settings.documents_dir / permitido.internal_filename).read_bytes() == PDF_BYTES

    def _auditoria_fallida(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("auditoría no disponible")

    antes = set(settings.documents_dir.iterdir())
    with monkeypatch.context() as parche:
        parche.setattr("crypto_manager.documents.service.record_audit", _auditoria_fallida)
        with pytest.raises(RuntimeError, match="auditoría no disponible"):
            document_service.upload(PDF_BYTES, "fallido.pdf")
    assert set(settings.documents_dir.iterdir()) == antes

    with pytest.raises(NotFoundError, match="no encontrado"):
        document_service.get_document("doc-inexistente")

    operacion = OperationService(session).create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            eur_amount=Decimal("100.00"),
        )
    )
    op_documento = document_service.upload(
        PDF_BYTES,
        "recibo.pdf",
        operation_id=operacion.id,
        description="Justificante de compra",
    )
    document_service.upload(PDF_BYTES + b" % fin", "otro.pdf")
    assert [doc.id for doc in document_service.list_documents(operation_id=operacion.id)] == [
        op_documento.id
    ]
    assert [doc.id for doc in document_service.list_documents(query="  JUSTIFICANTE ")] == [
        op_documento.id
    ]


def test_exporter_rechaza_float_y_formato_no_soportado(tmp_path: Path) -> None:
    """La exportación rechaza floats y formatos distintos de CSV o XLSX."""
    with pytest.raises(ValueError, match="float rechazado"):
        _cell(1.25)
    assert _cell({"a": 1}) == "{'a': 1}"
    assert _cell([1, 2]) == "[1, 2]"
    with pytest.raises(ValueError, match="Formato no soportado"):
        export_rows([{"importe": Decimal("1.00")}], "json", tmp_path / "salida.json")


def test_fx_rechaza_comision_rango_importe_y_tipo_no_positivo(
    settings: Settings, session: Session
) -> None:
    """El cálculo de comisión y el cliente de tipos rechazan valores fuera de rango."""
    with pytest.raises(DomainError, match=r"\[0, 1\)"):
        resolve_commission_pct(Decimal("1"), settings)
    with pytest.raises(DomainError, match=r"\[0, 1\)"):
        resolve_commission_pct(Decimal("-0.01"), settings)
    with pytest.raises(DomainError, match="decimal positivo"):
        quote_change(Decimal("0"), "EUR", "USD", settings=settings)
    with pytest.raises(DomainError, match=r"\[0, 1\)"):
        quote_change(Decimal("100.00"), "EUR", "USD", Decimal("1"), settings=settings)

    cliente = FrankfurterFxClient(
        settings,
        session,
        http=_FakeHttp({"date": "2026-06-10", "rate": "0"}),
    )
    with pytest.raises(ExternalError, match="no positivo"):
        cliente.get_rate(date(2026, 6, 10))


def test_fx_error_de_red_se_envuelve_sin_fabricar_tipo(
    settings: Settings, session: Session
) -> None:
    """Un fallo HTTP de Frankfurter se traduce a ExternalError sin guardar tipos."""

    class _HttpConError:
        def get(self, _url: str, *, params: dict[str, str], timeout: int) -> _FakeResponse:
            raise requests.ConnectionError("sin red")

    cliente = FrankfurterFxClient(settings, session, http=_HttpConError())
    with pytest.raises(ExternalError, match="No se pudo obtener el tipo de cambio"):
        cliente.get_rate(date(2026, 6, 10))


def test_reconciliation_y_taxation_son_interfaces_diferidas(session: Session) -> None:
    """Los motores de conciliación y fiscalidad declaran su implementación diferida."""
    conciliacion = ReconciliationEngine(session)
    assert conciliacion.session is session
    with pytest.raises(NotImplementedError, match="Phase 4"):
        conciliacion.suggest_matches()
    with pytest.raises(NotImplementedError, match="Phase 4"):
        conciliacion.suggest_matches(date(2026, 1, 1), date(2026, 12, 31))
    with pytest.raises(NotImplementedError, match="Phase 4"):
        conciliacion.apply_match("op-1", ["tx-1"], reason="pendiente")
    with pytest.raises(NotImplementedError, match="Phase 4"):
        conciliacion.unmatched_summary()

    fiscalidad = TaxEngine(session)
    assert fiscalidad.session is session
    with pytest.raises(NotImplementedError, match="Phase 5"):
        fiscalidad.build_tax_lots(2026)
    with pytest.raises(NotImplementedError, match="Phase 5"):
        fiscalidad.build_tax_events(2026)
    with pytest.raises(NotImplementedError, match="Phase 5"):
        fiscalidad.summary(2026)
