"""Fase 3: importación de extractos Revolut, cobertura de 90 días, adjuntos y explorador."""

from __future__ import annotations

import io
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from openpyxl import Workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.banking.enable_banking import EnableBankingProvider
from crypto_manager.banking.revolut_statements import (
    EXPECTED_HEADERS,
    RevolutStatementProvider,
    StatementImportError,
    parse_statement,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import (
    AuditLog,
    BankAccount,
    BankTransaction,
    Document,
    ImportBatch,
    SyncHistory,
)
from crypto_manager.models.types import to_madrid
from crypto_manager.operations.banking_coverage import (
    AIS_COVERAGE_DAYS,
    AIS_GAP_CODE,
    coverage_status,
    require_ais_allowed,
)
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import AccountingService, BankSyncService
from crypto_manager.ui import bank_explorer, dashboard
from crypto_manager.ui.bank_explorer import (
    render_coverage,
    render_transaction_detail,
    render_transactions,
)

HEADER_LINE = ",".join(EXPECTED_HEADERS)


def _csv(*rows: str) -> bytes:
    return ("\n".join([HEADER_LINE, *rows]) + "\n").encode("utf-8")


def _xlsx(*rows: tuple[Any, ...]) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.append(list(EXPECTED_HEADERS))
    for row in rows:
        sheet.append(list(row))
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def _walk(widget: widgets.Widget):
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _by_description(root: widgets.Widget, cls: type, description: str) -> Any:
    for widget in _walk(root):
        if isinstance(widget, cls) and widget.description == description:
            return widget
    raise AssertionError(f"No se encontró {cls.__name__} con descripción {description!r}")


def _button(root: widgets.Widget, label: str) -> widgets.Button:
    for widget in _walk(root):
        if isinstance(widget, widgets.Button) and widget.description == label:
            return widget
    raise AssertionError(f"No se encontró botón {label!r}")


def _html(root: widgets.Widget) -> str:
    return "".join(w.value for w in _walk(root) if isinstance(w, widgets.HTML))


def _upload(widget: widgets.FileUpload, name: str, content: bytes) -> None:
    widget.value = (
        {
            "name": name,
            "type": "application/octet-stream",
            "size": len(content),
            "content": content,
            "last_modified": datetime.now(UTC),
        },
    )


# --- Parser CSV/XLSX ---


def test_parse_statement_csv_con_cabeceras_de_la_muestra() -> None:
    day = date.today().isoformat()
    content = _csv(
        f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,21.48",
        f"Card Payment,Current,{day} 09:00:00,{day} 09:00:01,Compra été,15.00,0.00,EUR,COMPLETED,25.24",
    )
    parsed = parse_statement(content, "extracto.csv")
    assert parsed["source_format"] == "csv"
    assert parsed["row_count"] == 2
    # El saldo corresponde a la fila más reciente en orden cronológico, aunque el fichero venga invertido.
    assert parsed["eur_balance"] == Decimal("21.48")
    first, second = parsed["rows"]
    assert first["booking_date"] == date.today()
    assert first["amount_eur"] == Decimal("-3.76")
    assert first["direction"] == "outgoing"
    assert first["status"] == "completed"
    assert first["account_key"] == "revolut-current-eur"
    assert second["direction"] == "incoming"
    assert first["fingerprint"] != second["fingerprint"]


def test_parse_statement_xlsx_y_orden_distinto_de_columnas() -> None:
    day = date.today().isoformat()
    book = Workbook()
    sheet = book.active
    headers = list(reversed(EXPECTED_HEADERS))
    values = {
        "Type": "Transfer",
        "Product": "Current",
        "Started Date": f"{day} 18:39:14",
        "Completed Date": f"{day} 18:39:15",
        "Description": "To Ejemplo",
        "Amount": "-3.76",
        "Fee": "0.00",
        "Currency": "EUR",
        "State": "COMPLETED",
        "Balance": "10.24",
    }
    sheet.append(headers)
    sheet.append([values[header] for header in headers])
    buffer = io.BytesIO()
    book.save(buffer)
    parsed = parse_statement(buffer.getvalue(), "extracto.xlsx")
    assert parsed["source_format"] == "xlsx"
    assert parsed["row_count"] == 1
    assert parsed["eur_balance"] == Decimal("10.24")
    assert parsed["rows"][0]["amount_eur"] == Decimal("-3.76")


@pytest.mark.parametrize(
    ("content", "name", "code"),
    [
        (b"Otra,Cosa\n1,2\n", "extracto.csv", "EXTRACTO_CABECERAS_INVALIDAS"),
        (b"", "extracto.csv", "EXTRACTO_NO_LEIBLE"),
        (b"", "extracto.pdf", "EXTRACTO_FORMATO_NO_SOPORTADO"),
        (
            _csv(
                "Transfer,Current,2026-07-01 10:00:00,2026-07-01 10:00:01,To Ejemplo,-3.76,0.00,USD,COMPLETED,10.24"
            ),
            "extracto.csv",
            "EXTRACTO_MONEDA_NO_SOPORTADA",
        ),
        (
            _csv(
                "Transfer,Current,fecha-mala,2026-07-01 10:00:01,To Ejemplo,-3.76,0.00,EUR,COMPLETED,10.24"
            ),
            "extracto.csv",
            "EXTRACTO_FILA_INVALIDA",
        ),
        (HEADER_LINE.encode(), "extracto.csv", "EXTRACTO_VACIO"),
    ],
)
def test_parse_statement_rechaza_formatos_invalidos(content: bytes, name: str, code: str) -> None:
    with pytest.raises(StatementImportError) as error:
        parse_statement(content, name)
    assert error.value.code == code


# --- Cobertura de 90 días desde la última sincronización correcta ---

_REF = date(2026, 12, 27)


def _hoy_madrid() -> date:
    return to_madrid(datetime.now(UTC)).date()


def _ahora_menos(dias: int) -> datetime:
    """Mediodía UTC de hace ``dias`` días respecto a ``_REF``."""
    return datetime(2026, 12, 27, 12, tzinfo=UTC) - timedelta(days=dias)


def _cuenta(session: Session, provider: str = "revolut") -> BankAccount:
    account = BankAccount(provider=provider, name="Cuenta de prueba")
    session.add(account)
    session.flush()
    return account


def _movimiento(
    session: Session, account: BankAccount, booking_date: date, fingerprint: str
) -> None:
    session.add(
        BankTransaction(
            account_id=account.id,
            provider=account.provider,
            booking_date=booking_date,
            amount_eur=Decimal("1.00"),
            fingerprint=fingerprint,
        )
    )
    session.flush()


def _sincronizacion(
    session: Session,
    *,
    provider: str,
    finished_at: datetime | None,
    status: str = "success",
    source_type: str = "bank",
) -> None:
    session.add(
        SyncHistory(
            source_type=source_type,
            provider=provider,
            target="prueba",
            status=status,
            finished_at=finished_at,
        )
    )
    session.flush()


def test_cobertura_bloquea_ais_sin_movimientos_y_siempre_permite_csv(session: Session) -> None:
    status = coverage_status(session, today=_REF)
    assert status["requires_csv"] is True
    assert status["ais_allowed"] is False
    assert status["csv_import_allowed"] is True
    with pytest.raises(DomainError) as error:
        require_ais_allowed(session, today=_REF)
    assert error.value.code == AIS_GAP_CODE


def test_cobertura_permite_ais_con_sincronizacion_reciente_y_movimiento_antiguo(
    session: Session,
) -> None:
    cuenta = _cuenta(session)
    _movimiento(session, cuenta, date(2026, 7, 1), "antiguo-reciente")
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(0))
    status = coverage_status(session, today=_REF)
    assert status["last_booking_date"] == date(2026, 7, 1)
    assert status["ais_allowed"] is True
    assert status["requires_csv"] is False
    assert status["gap_days"] == 0
    assert "más de" not in status["message"]
    assert "extracto CSV/XLSX actualizado" not in status["message"]
    assert require_ais_allowed(session, today=_REF)["ais_allowed"] is True


def test_cobertura_bloquea_ais_con_sincronizacion_mayor_a_90_dias(session: Session) -> None:
    cuenta = _cuenta(session)
    _movimiento(session, cuenta, date(2026, 12, 26), "reciente-con-sync-antigua")
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(AIS_COVERAGE_DAYS + 1))
    status = coverage_status(session, today=_REF)
    assert status["requires_csv"] is True
    assert status["ais_allowed"] is False
    assert status["gap_days"] == AIS_COVERAGE_DAYS + 1
    assert status["csv_import_allowed"] is True
    with pytest.raises(DomainError) as error:
        require_ais_allowed(session, today=_REF)
    assert error.value.code == AIS_GAP_CODE


def test_cobertura_bloquea_ais_con_movimientos_sin_sincronizacion(session: Session) -> None:
    cuenta = _cuenta(session)
    _movimiento(session, cuenta, date(2026, 12, 26), "sin-sync")
    status = coverage_status(session, today=_REF)
    assert status["requires_csv"] is True
    assert status["ais_allowed"] is False
    assert status["last_sync_at"] is None
    assert status["last_sync_date"] is None
    assert status["last_sync_source"] is None
    assert status["gap_days"] is None
    assert "extracto CSV/XLSX actualizado" in status["message"]
    with pytest.raises(DomainError) as error:
        require_ais_allowed(session, today=_REF)
    assert error.value.code == AIS_GAP_CODE


def test_cobertura_permite_ais_en_el_limite_de_90_dias(session: Session) -> None:
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(AIS_COVERAGE_DAYS))
    status = coverage_status(session, today=_REF)
    assert status["gap_days"] == AIS_COVERAGE_DAYS
    assert status["ais_allowed"] is True
    assert require_ais_allowed(session, today=_REF)["ais_allowed"] is True


def test_cobertura_informa_fecha_y_origen_de_la_sincronizacion(session: Session) -> None:
    finished = datetime(2026, 12, 26, 8, 30, tzinfo=UTC)
    _sincronizacion(session, provider="enable_banking", finished_at=finished)
    status = coverage_status(session, today=_REF)
    assert status["last_sync_source"] == "ais"
    assert status["last_sync_date"] == date(2026, 12, 26)
    assert status["last_sync_at"] == finished
    assert status["gap_days"] == 1
    assert "sincronización AIS" in status["message"]


def test_cobertura_ignora_sincronizaciones_no_correctas(session: Session) -> None:
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(5))
    _sincronizacion(session, provider="enable_banking", status="error", finished_at=_ahora_menos(1))
    _sincronizacion(session, provider="enable_banking", finished_at=None)
    _sincronizacion(session, provider="otro_banco", finished_at=_ahora_menos(0))
    status = coverage_status(session, today=_REF)
    assert status["last_sync_source"] == "csv"
    assert status["last_sync_date"] == date(2026, 12, 22)
    assert status["gap_days"] == 5


def test_cobertura_bloquea_ais_con_movimientos_recientes_y_sincronizacion_antigua(
    session: Session,
) -> None:
    cuenta = _cuenta(session)
    _movimiento(session, cuenta, _REF, "hoy-1")
    _movimiento(session, cuenta, _REF - timedelta(days=1), "hoy-2")
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(120))
    status = coverage_status(session, today=_REF)
    assert status["requires_csv"] is True
    assert status["gap_days"] == 120
    with pytest.raises(DomainError) as error:
        require_ais_allowed(session, today=_REF)
    assert error.value.code == AIS_GAP_CODE


def test_cobertura_usa_la_sincronizacion_mas_reciente(session: Session) -> None:
    # La fila con id menor es la más reciente por finished_at: el criterio no es el id.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(2))
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(10))
    status = coverage_status(session, today=_REF)
    assert status["last_sync_source"] == "ais"
    assert status["gap_days"] == 2


def test_cobertura_fallo_de_sincronizacion_no_cambia_la_ultima_correcta(
    settings: Settings, session: Session
) -> None:
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(3))
    _sincronizacion(session, provider="enable_banking", status="error", finished_at=_ahora_menos(0))
    with pytest.raises(DomainError):
        BankSyncService(session, settings).import_statement(b"Otra,Cosa\n1,2\n", "malo.csv")
    session.flush()
    status = coverage_status(session, today=_REF)
    assert status["last_sync_source"] == "csv"
    assert status["last_sync_date"] == date(2026, 12, 24)
    assert status["gap_days"] == 3


def test_cobertura_fecha_de_sincronizacion_en_europe_madrid(session: Session) -> None:
    # 23:30 UTC del 27 de diciembre ya es 28 de diciembre en Europe/Madrid.
    finished = datetime(2026, 12, 27, 23, 30, tzinfo=UTC)
    _sincronizacion(session, provider="revolut", finished_at=finished)
    status = coverage_status(session, today=date(2026, 12, 28))
    assert status["last_sync_date"] == date(2026, 12, 28)
    assert status["last_sync_date"] != finished.date()
    assert status["gap_days"] == 0
    assert status["last_sync_at"] == finished


def test_cobertura_no_expone_datos_personales(settings: Settings, session: Session) -> None:
    day = _hoy_madrid().isoformat()
    content = _csv(
        f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Contraparte Secreta,-123.45,0.00,EUR,COMPLETED,500.00",
    )
    BankSyncService(session, settings).import_statement(content, "extracto-privado-secreto.csv")
    antes_sync = len(session.scalars(select(SyncHistory)).all())
    antes_audit = len(session.scalars(select(AuditLog)).all())

    status = coverage_status(session, today=_hoy_madrid())

    assert set(status) == {
        "as_of",
        "cutoff",
        "max_ais_days",
        "transaction_count",
        "last_booking_date",
        "last_sync_at",
        "last_sync_date",
        "last_sync_source",
        "gap_days",
        "requires_csv",
        "ais_allowed",
        "csv_import_allowed",
        "message",
    }
    texto = f"{status['message']} {status['last_sync_source']}"
    assert "Contraparte Secreta" not in texto
    assert "extracto-privado" not in texto
    assert "123.45" not in texto
    # La cobertura es de solo lectura: no añade sincronizaciones ni auditoría.
    assert len(session.scalars(select(SyncHistory)).all()) == antes_sync
    assert len(session.scalars(select(AuditLog)).all()) == antes_audit


def _sesion_ais(
    session: Session, *, status: str, checkpoint: dict[str, Any] | None, finished_at: datetime
) -> None:
    """Fila de estado de la sesión AIS: ``authorized`` o ``revoked``, con checkpoint."""
    session.add(
        SyncHistory(
            source_type="bank",
            provider="enable_banking",
            target="prueba",
            status=status,
            checkpoint=checkpoint,
            finished_at=finished_at,
        )
    )
    session.flush()


def test_cobertura_ignora_estado_de_sesion_ais(settings: Settings, session: Session) -> None:
    # RF-11 y CB-01: authorized y revoked no son sincronización correcta.
    _sesion_ais(
        session,
        status="authorized",
        checkpoint={"session_id": "sesion-1"},
        finished_at=_ahora_menos(0),
    )
    _sesion_ais(
        session,
        status="revoked",
        checkpoint={"session_id": "sesion-1", "revoked_at": "2026-12-27T11:00:00Z"},
        finished_at=_ahora_menos(1),
    )
    status = coverage_status(session, today=_REF)
    assert status["last_sync_at"] is None
    assert status["last_sync_date"] is None
    assert status["last_sync_source"] is None
    assert status["requires_csv"] is True
    assert status["ais_allowed"] is False

    # Tras una sincronización correcta, authorized y revoked posteriores no la desplazan.
    finished = _ahora_menos(4)
    _sincronizacion(session, provider="enable_banking", finished_at=finished)
    _sesion_ais(
        session,
        status="revoked",
        checkpoint={"session_id": "sesion-1", "revoked_at": "2026-12-27T11:00:00Z"},
        finished_at=_ahora_menos(0),
    )
    status = coverage_status(session, today=_REF)
    assert status["last_sync_at"] == finished
    assert status["last_sync_source"] == "ais"
    assert status["gap_days"] == 4

    # La sesión AIS se carga desde la última fila con checkpoint no nulo, aunque una
    # sincronización success posterior no lleve checkpoint.
    _sesion_ais(
        session,
        status="authorized",
        checkpoint={"session_id": "sesion-antigua"},
        finished_at=_ahora_menos(10),
    )
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(2))
    _sesion_ais(
        session,
        status="authorized",
        checkpoint={"session_id": "sesion-nueva"},
        finished_at=_ahora_menos(1),
    )
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(0))
    proveedor = EnableBankingProvider(settings, session)
    assert proveedor._session_id == "sesion-nueva"


# --- Importación, idempotencia, saldo y listado ---


def test_import_statement_guarda_lote_saldo_y_es_idempotente(
    settings: Settings, session: Session
) -> None:
    day = date.today().isoformat()
    content = _csv(
        f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,21.48",
        f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,21.48",
        f"Card Payment,Current,{day} 09:00:00,{day} 09:00:01,Compra,15.00,0.00,EUR,COMPLETED,25.24",
        f"Fee,Current,{day} 08:00:00,,Cuota,1.00,0.00,EUR,PENDING,25.24",
        f"Exchange,Current,{day} 07:00:00,{day} 07:00:01,Cambio revertido,0.00,0.00,EUR,REVERTED,25.24",
    )
    service = BankSyncService(session, settings)
    result = service.import_statement(content, "extracto.csv")
    assert result["row_count"] == 4
    assert result["inserted"] == 4  # dos filas idénticas se conservan por ocurrencia
    assert result["skipped"] == 1  # estado REVERTED no se importa
    assert result["eur_balance"] == "21.48"

    second = service.import_statement(content, "extracto.csv")
    assert second["inserted"] == 0
    assert second["duplicates"] == 4
    assert len(session.scalars(select(BankTransaction)).all()) == 4

    batch = session.scalars(select(ImportBatch).order_by(ImportBatch.id)).first()
    assert batch is not None
    assert batch.provider == "revolut"
    assert batch.source_format == "csv"
    assert batch.summary_json == {"eur_balance": "21.48"}
    assert AccountingService(session).dashboard_summary()["eur_revolut_balance"] == Decimal("21.48")
    assert service.coverage()["ais_allowed"] is True

    with pytest.raises(DomainError) as error:
        service.import_statement(content, "extracto.txt")
    assert error.value.code == "EXTRACTO_FORMATO_NO_SOPORTADO"


def test_import_statement_xlsx_actualiza_cobertura(settings: Settings, session: Session) -> None:
    day = date.today().isoformat()
    content = _xlsx(
        (
            "Transfer",
            "Current",
            f"{day} 10:00:00",
            f"{day} 10:00:01",
            "To Ejemplo",
            "-3.76",
            "0.00",
            "EUR",
            "COMPLETED",
            "12.50",
        ),
    )
    result = BankSyncService(session, settings).import_statement(content, "extracto.xlsx")
    assert result["source_format"] == "xlsx"
    assert result["inserted"] == 1
    assert BankSyncService(session, settings).coverage()["ais_allowed"] is True
    # La importación cuenta como sincronización correcta de origen csv.
    status = coverage_status(session, today=_hoy_madrid())
    assert status["last_sync_source"] == "csv"
    assert status["last_sync_date"] == _hoy_madrid()
    assert status["gap_days"] == 0
    assert status["ais_allowed"] is True


def test_list_transactions_filtros_orden_y_validacion(settings: Settings, session: Session) -> None:
    day = date.today().isoformat()
    BankSyncService(session, settings).import_statement(
        _csv(
            f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Elena,-3.76,0.00,EUR,COMPLETED,10.24",
            f"Card Payment,Current,{day} 09:00:00,{day} 09:00:01,Supermercado,15.00,0.00,EUR,COMPLETED,25.24",
            f"Fee,Current,{day} 08:00:00,,Mantenimiento,1.00,0.00,EUR,PENDING,25.24",
        ),
        "extracto.csv",
    )
    service = BankSyncService(session, settings)
    all_rows = service.list_transactions()
    assert len(all_rows) == 3
    assert all(isinstance(row["amount_eur"], Decimal) for row in all_rows)
    assert all_rows[0]["booking_date"] == date.today()

    assert len(service.list_transactions(BankTransactionFilter(direction="outgoing"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(direction="incoming"))) == 2
    assert len(service.list_transactions(BankTransactionFilter(status="pending"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(text="elena"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(amount=Decimal("3.76")))) == 1
    assert len(service.list_transactions(BankTransactionFilter(provider="enable_banking"))) == 0
    assert (
        len(
            service.list_transactions(
                BankTransactionFilter(date_from=date.today(), date_to=date.today())
            )
        )
        == 3
    )
    assert service.list_transactions(sort_by="amount", descending=False)[0][
        "amount_eur"
    ] == Decimal("-3.76")
    elena = next(row for row in all_rows if row["description"] == "To Elena")
    assert service.get_transaction(elena["id"])["description"] == "To Elena"
    with pytest.raises(NotFoundError):
        service.get_transaction(9999)
    with pytest.raises(DomainError) as error:
        service.list_transactions(
            BankTransactionFilter(date_from=date.today(), date_to=date.today() - timedelta(days=1))
        )
    assert error.value.code == "FILTRO_NO_VALIDO"
    with pytest.raises(DomainError) as error:
        service.list_transactions(sort_by="inexistente")  # type: ignore[arg-type]
    assert error.value.code == "FILTRO_NO_VALIDO"


# --- Adjuntos bancarios ---


def test_documentos_asociados_a_movimientos_bancarios(
    services: Any, settings: Settings, session: Session
) -> None:
    day = date.today().isoformat()
    BankSyncService(session, settings).import_statement(
        _csv(
            f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,10.24",
        ),
        "extracto.csv",
    )
    tx_id = session.scalars(select(BankTransaction)).one().id
    docs = services.documents
    doc = docs.upload(
        b"%PDF-1.4\n%%EOF\n",
        "justificante.pdf",
        category="justificante",
        bank_transaction_id=tx_id,
    )
    assert doc.bank_transaction_id == tx_id
    assert [d.id for d in docs.list_documents(bank_transaction_id=tx_id)] == [doc.id]
    assert docs.list_documents(bank_transaction_id=tx_id + 1) == []
    assert docs.inventory_rows()[0]["bank_transaction_id"] == tx_id

    with pytest.raises(DomainError):
        docs.upload(b"%PDF-1.4\n%%EOF\n", "otro.pdf", bank_transaction_id=9999)

    assert BankSyncService(session, settings).get_transaction(tx_id)["documents"][0]["id"] == doc.id
    unlinked = docs.unassociate_bank_transaction(doc.id, reason="Prueba")
    assert unlinked.bank_transaction_id is None
    associated = docs.associate_bank_transaction(doc.id, tx_id, reason="Prueba")
    assert associated.bank_transaction_id == tx_id
    from crypto_manager.models import AuditLog

    session.flush()  # autoflush=False: record_audit solo añade en sesión
    acciones = session.scalars(
        select(AuditLog.action).where(
            AuditLog.entity_type == "document", AuditLog.entity_id == doc.id
        )
    ).all()
    assert "create" in acciones
    assert "unassociate_bank_transaction" in acciones
    assert "associate_bank_transaction" in acciones


# --- Explorador bancario y tablero ---


def test_bank_explorer_muestra_cobertura_y_bloquea_ais_sin_csv_reciente(
    settings: Settings, session: Session
) -> None:
    viewer = bank_explorer.build_bank_explorer(settings)
    html_text = _html(viewer)
    assert "importa un extracto CSV/XLSX actualizado" in html_text
    assert _by_description(viewer, widgets.Button, "Iniciar autorización").disabled is True
    assert _by_description(viewer, widgets.Button, "Completar y sincronizar").disabled is True
    assert _by_description(viewer, widgets.Text, "Código SCA").disabled is True
    assert _by_description(viewer, widgets.Button, "Importar CSV/XLSX").disabled is False
    assert "No hay movimientos bancarios" in html_text

    # La importación desde la UI cierra el hueco y habilita AIS.
    day = date.today().isoformat()
    upload = _by_description(viewer, widgets.FileUpload, "Extracto")
    _upload(
        upload,
        "extracto.csv",
        _csv(
            f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,10.24",
        ),
    )
    _button(viewer, "Importar CSV/XLSX").click()
    assert _by_description(viewer, widgets.Button, "Iniciar autorización").disabled is False
    assert "Saldo Revolut EUR:</strong> 10.24" in _html(viewer)
    assert "To Ejemplo" in _html(viewer)


def test_bank_explorer_filtros_paginacion_y_adjuntos(settings: Settings, session: Session) -> None:
    day = date.today().isoformat()
    rows = [
        f"Transfer,Current,{day} {hour:02d}:00:00,{day} {hour:02d}:00:01,To Ejemplo {hour},-1.00,0.00,EUR,COMPLETED,{100 - hour}.00"
        for hour in range(12)
    ]
    BankSyncService(session, settings).import_statement(_csv(*rows), "extracto.csv")
    session.commit()  # el explorador abre sesión propia y solo ve filas confirmadas
    viewer = bank_explorer.build_bank_explorer(settings)
    assert "Página 1 de 2" in _html(viewer)
    assert "12 movimientos" in _html(viewer)
    _button(viewer, "»").click()
    assert "Página 2 de 2" in _html(viewer)

    _by_description(viewer, widgets.Text, "Texto").value = "To Ejemplo 5"
    _button(viewer, "Aplicar filtros").click()
    assert "1 movimientos" in _html(viewer)
    _button(viewer, "Limpiar").click()
    assert "12 movimientos" in _html(viewer)

    _upload(
        _by_description(viewer, widgets.FileUpload, "Adjunto"),
        "recibo.pdf",
        b"%PDF-1.4\n%%EOF\n",
    )
    _button(viewer, "Subir adjunto").click()
    assert "Adjunto guardado: recibo.pdf" in _html(viewer)
    assert session.scalars(select(Document)).one().bank_transaction_id is not None
    _button(viewer, "Desvincular adjunto").click()
    assert "Adjunto desvinculado" in _html(viewer)
    assert session.scalars(select(Document)).one().bank_transaction_id is None


def test_bank_explorer_renderizado_escapa_datos() -> None:
    coverage = {
        "requires_csv": True,
        "message": "<script>alert(1)</script>",
    }
    assert "<script>" not in render_coverage(coverage)
    detail = render_transaction_detail(
        {
            "booking_date": date(2026, 7, 1),
            "value_date": None,
            "direction": "outgoing",
            "amount_eur": Decimal("-3.76"),
            "currency": "EUR",
            "status": "completed",
            "counterparty_name": "<b>Ejemplo</b>",
            "counterparty_iban_masked": None,
            "reference": None,
            "description": "x",
            "provider": "revolut",
            "provider_tx_id": None,
            "source_file": "extracto.csv",
            "source_format": "csv",
            "classification": None,
            "operation_id": None,
            "documents": [
                {
                    "original_filename": "<img>.pdf",
                    "file_type": "pdf",
                    "file_size": 10,
                    "uploaded_at": None,
                }
            ],
        }
    )
    assert "<b>Ejemplo</b>" not in detail
    assert "<img>.pdf" not in detail
    assert render_transactions([]) != ""


def test_dashboard_conecta_cobertura_y_adjuntos_bancarios(
    settings: Settings, session: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    tab = dashboard.build_dashboard(settings)
    tab.refresh()
    assert "importa un extracto CSV/XLSX actualizado" in _html(tab)
    assert _by_description(tab, widgets.Button, "Iniciar autorización").disabled is True

    day = date.today().isoformat()
    _upload(
        _by_description(tab, widgets.FileUpload, "Extracto"),
        "extracto.csv",
        _csv(
            f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,10.24",
        ),
    )
    _by_description(tab, widgets.Button, "Importar CSV/XLSX").click()
    assert "Extracto importado:" in capsys.readouterr().out
    assert _by_description(tab, widgets.Button, "Iniciar autorización").disabled is False
    assert "10.24" in _html(tab)

    _upload(
        _by_description(tab, widgets.FileUpload, "Seleccionar"),
        "justificante.pdf",
        b"%PDF-1.4\n%%EOF\n",
    )
    _by_description(tab, widgets.Text, "Mov. banca ID").value = "1"
    _by_description(tab, widgets.Button, "Subir").click()
    assert "Documento guardado:" in capsys.readouterr().out
    assert session.scalars(select(Document)).one().bank_transaction_id == 1


# --- Proveedor sin estado ---


def test_revolut_provider_importa_fichero_sin_red(tmp_path: Any, session: Session) -> None:
    day = date.today().isoformat()
    path = tmp_path / "extracto.csv"
    path.write_text(
        HEADER_LINE
        + "\n"
        + f"Transfer,Current,{day} 18:39:14,{day} 18:39:15,To Ejemplo,-3.76,0.00,EUR,COMPLETED,10.24\n",
        encoding="utf-8",
    )
    provider = RevolutStatementProvider()
    assert provider.__dict__ == {}
    assert provider.get_connection_status() == {
        "provider": "revolut",
        "status": "statement_import_only",
        "connected": False,
    }
    result = provider.import_file(path, session=session)
    assert result["inserted"] == 1
    assert result["eur_balance"] == "10.24"
