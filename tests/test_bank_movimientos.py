"""Movimientos bancarios: listado, filtros, adjuntos y explorador."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import BankAccount, BankTransaction, Document, SyncHistory
from crypto_manager.models.types import to_madrid
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import BankSyncService
from crypto_manager.ui import bank_explorer, dashboard
from crypto_manager.ui.bank_explorer import render_transaction_detail, render_transactions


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


def _cuenta(session: Session, provider: str = "revolut") -> BankAccount:
    account = BankAccount(provider=provider, name="Cuenta de prueba")
    session.add(account)
    session.flush()
    return account


def _movimiento(
    session: Session,
    account: BankAccount,
    *,
    booking: date,
    description: str,
    amount: str,
    status: str = "completed",
    fingerprint: str,
) -> BankTransaction:
    """Inserta un movimiento con el signo ya guardado: negativo si sale dinero."""
    value = Decimal(amount)
    tx = BankTransaction(
        account_id=account.id,
        provider=account.provider,
        source_file="prueba.csv",
        booking_date=booking,
        description=description,
        counterparty_name=description,
        amount_eur=value,
        currency="EUR",
        status=status,
        direction="outgoing" if value < 0 else "incoming",
        fingerprint=fingerprint,
    )
    session.add(tx)
    session.flush()
    return tx


# --- Listado y filtros ---


def test_list_transactions_filtros_orden_y_validacion(settings: Settings, session: Session) -> None:
    hoy = date.today()
    cuenta = _cuenta(session)
    _movimiento(
        session,
        cuenta,
        booking=hoy,
        description="To Elena",
        amount="-3.76",
        fingerprint="mov-elena",
    )
    _movimiento(
        session,
        cuenta,
        booking=hoy,
        description="Supermercado",
        amount="15.00",
        fingerprint="mov-super",
    )
    _movimiento(
        session,
        cuenta,
        booking=hoy,
        description="Mantenimiento",
        amount="1.00",
        status="pending",
        fingerprint="mov-mant",
    )
    service = BankSyncService(session, settings)
    all_rows = service.list_transactions()
    assert len(all_rows) == 3
    assert all(isinstance(row["amount_eur"], Decimal) for row in all_rows)
    assert all_rows[0]["booking_date"] == hoy

    assert len(service.list_transactions(BankTransactionFilter(direction="outgoing"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(direction="incoming"))) == 2
    assert len(service.list_transactions(BankTransactionFilter(status="pending"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(text="elena"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(amount=Decimal("3.76")))) == 1
    assert len(service.list_transactions(BankTransactionFilter(provider="enable_banking"))) == 0
    assert len(service.list_transactions(BankTransactionFilter(date_from=hoy, date_to=hoy))) == 3
    assert service.list_transactions(sort_by="amount", descending=False)[0][
        "amount_eur"
    ] == Decimal("-3.76")
    elena = next(row for row in all_rows if row["description"] == "To Elena")
    assert service.get_transaction(elena["id"])["description"] == "To Elena"
    with pytest.raises(NotFoundError):
        service.get_transaction(9999)
    with pytest.raises(DomainError) as error:
        service.list_transactions(
            BankTransactionFilter(date_from=hoy, date_to=hoy - timedelta(days=1))
        )
    assert error.value.code == "FILTRO_NO_VALIDO"
    with pytest.raises(DomainError) as error:
        service.list_transactions(sort_by="inexistente")  # type: ignore[arg-type]
    assert error.value.code == "FILTRO_NO_VALIDO"


# --- Adjuntos bancarios ---


def test_documentos_asociados_a_movimientos_bancarios(
    services: Any, settings: Settings, session: Session
) -> None:
    cuenta = _cuenta(session)
    _movimiento(
        session,
        cuenta,
        booking=date.today(),
        description="To Ejemplo",
        amount="-3.76",
        fingerprint="mov-adjunto",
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


# --- Explorador bancario ---


def test_bank_explorer_filtros_paginacion_y_adjuntos(settings: Settings, session: Session) -> None:
    hoy = date.today()
    cuenta = _cuenta(session)
    for hour in range(12):
        _movimiento(
            session,
            cuenta,
            booking=hoy,
            description=f"To Ejemplo {hour}",
            amount="-1.00",
            fingerprint=f"mov-pag-{hour}",
        )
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


# --- Aviso de última actualización, orden y ausencia de importación ---

_BOTONES_AIS = ("Estado AIS", "Iniciar autorización", "Sincronizar", "Revocar sesión")


def test_explorador_muestra_solo_la_fecha_de_ultima_actualizacion(
    settings: Settings, session: Session
) -> None:
    # Escenario 6, RGPD-01 y RGPD-02: solo la fecha, sin importes ni contrapartes, y ningún
    # botón AIS deshabilitado.
    finalizada = datetime.now(UTC) - timedelta(days=2)
    session.add(
        SyncHistory(
            source_type="bank",
            provider="enable_banking",
            target="prueba",
            status="success",
            finished_at=finalizada,
        )
    )
    cuenta = _cuenta(session)
    _movimiento(
        session,
        cuenta,
        booking=date(2026, 6, 1),
        description="Contraparte Secreta",
        amount="-12.34",
        fingerprint="aviso-1",
    )
    session.commit()  # el explorador abre sesión propia y solo ve filas confirmadas

    viewer = bank_explorer.build_bank_explorer(settings)
    esperado = f"Última actualización: {to_madrid(finalizada).date().isoformat()}."
    aviso = next(
        w.value for w in _walk(viewer) if isinstance(w, widgets.HTML) and esperado in w.value
    )
    assert "Contraparte Secreta" not in aviso
    assert "12.34" not in aviso and "12,34" not in aviso
    for boton in _walk(viewer):
        if isinstance(boton, widgets.Button) and boton.description in _BOTONES_AIS:
            assert not boton.disabled, boton.description


def _indice(hijos: list[widgets.Widget], predicado: Any) -> int:
    for posicion, hijo in enumerate(hijos):
        if predicado(hijo):
            return posicion
    raise AssertionError("No se encontró el bloque buscado")


def test_explorador_pone_resumen_encima_de_los_filtros(
    settings: Settings, session: Session
) -> None:
    # Escenario 7 y RF-03: resumen, filtros, lista y paginación en ese orden; el detalle después.
    cuenta = _cuenta(session)
    _movimiento(
        session,
        cuenta,
        booking=date(2026, 6, 1),
        description="Orden Ejemplo",
        amount="-1.00",
        fingerprint="orden-1",
    )
    session.commit()

    viewer = bank_explorer.build_bank_explorer(settings)
    _button(viewer, "Aplicar filtros").click()
    assert "<h4>Resumen</h4>" in _html(viewer)

    hijos = list(viewer.children)
    movimientos = _indice(
        hijos, lambda w: isinstance(w, widgets.HTML) and w.value == "<h4>Movimientos</h4>"
    )
    resumen = _indice(
        hijos, lambda w: isinstance(w, widgets.HTML) and "<h4>Resumen</h4>" in w.value
    )
    filtro_texto = _indice(
        hijos,
        lambda w: any(isinstance(t, widgets.Text) and t.description == "Texto" for t in _walk(w)),
    )
    boton_filtrar = _indice(
        hijos,
        lambda w: any(
            isinstance(b, widgets.Button) and b.description == "Aplicar filtros" for b in _walk(w)
        ),
    )
    detalle = _indice(
        hijos,
        lambda w: isinstance(w, widgets.HTML) and w.value == "<h4>Detalle y justificantes</h4>",
    )

    assert movimientos < resumen < filtro_texto < boton_filtrar < detalle


def test_explorador_y_tablero_sin_importacion_de_extractos(
    settings: Settings, session: Session
) -> None:
    # Escenario 8 y RF-04: ni el explorador ni la pestaña Banca tienen subida o importación de
    # extractos. El único adjunto del explorador es el de justificantes.
    session.commit()

    def revisar(raiz: widgets.Widget, subidas_permitidas: set[str]) -> None:
        for widget in _walk(raiz):
            descripcion = str(getattr(widget, "description", "") or "")
            assert "xtracto" not in descripcion.lower(), descripcion
            assert "mportar" not in descripcion.lower(), descripcion
            assert "mportación" not in descripcion.lower(), descripcion
            if isinstance(widget, widgets.FileUpload):
                assert descripcion in subidas_permitidas, descripcion

    explorador = bank_explorer.build_bank_explorer(settings)
    revisar(explorador, {"Adjunto"})
    assert "Importación de extractos" not in _html(explorador)

    tablero = dashboard.build_dashboard(settings)
    revisar(tablero, {"Seleccionar"})
    assert "Importación de extractos" not in _html(tablero)


def test_explorador_y_tablero_sin_codigo_manual_ni_proveedor(
    settings: Settings, session: Session
) -> None:
    # Escenario 4, RF-05 y RF-09: sin «Código SCA», sin «Completar y sincronizar» y sin filtro
    # «Proveedor»; sí «Iniciar autorización», «Sincronizar» y «Revocar sesión».
    session.commit()
    explorador = bank_explorer.build_bank_explorer(settings)
    tablero = dashboard.build_dashboard(settings)

    for raiz in (explorador, tablero):
        descripciones = {str(getattr(w, "description", "") or "") for w in _walk(raiz)}
        assert "Código SCA" not in descripciones
        assert "Completar y sincronizar" not in descripciones
        for boton in ("Iniciar autorización", "Sincronizar", "Revocar sesión"):
            assert boton in descripciones, boton

    filtros = {
        w.description for w in _walk(explorador) if isinstance(w, (widgets.Text, widgets.Dropdown))
    }
    assert "Proveedor" not in filtros
    assert {"Sentido", "Estado", "Texto", "Desde", "Hasta", "Importe"} <= filtros
