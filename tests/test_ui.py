"""Contrato del tablero ipywidgets con la base de datos temporal."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import ipywidgets as widgets
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, Document, Operation
from crypto_manager.operations.schemas import CashMovementCreate
from crypto_manager.operations.service import CashService
from crypto_manager.ui.dashboard import build_dashboard

EXPECTED_TITLES = [
    "Dashboard",
    "Operaciones",
    "Banca",
    "Wallets",
    "Efectivo",
    "Conciliación",
    "Fiscalidad",
    "Documentos",
]


def _walk(widget: widgets.Widget) -> Iterator[widgets.Widget]:
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _by_description(tab: widgets.Tab, cls: type, description: str) -> Any:
    for widget in _walk(tab):
        if isinstance(widget, cls) and widget.description == description:
            return widget
    raise AssertionError(f"No se encontró {cls.__name__} con descripción {description!r}")


def _button(tab: widgets.Tab, label: str) -> widgets.Button:
    for widget in _walk(tab):
        if isinstance(widget, widgets.Button) and widget.description == label:
            return widget
    raise AssertionError(f"No se encontró botón {label!r}")


def test_build_dashboard_devuelve_tab_con_8_pestanas_y_controles(
    settings: Settings,
) -> None:
    tab = build_dashboard(settings)
    assert isinstance(tab, widgets.Tab)
    assert len(tab.children) == 8
    assert [tab.get_title(i) for i in range(8)] == EXPECTED_TITLES
    all_widgets = list(_walk(tab))
    assert any(isinstance(w, widgets.Button) for w in all_widgets)
    assert any(isinstance(w, widgets.Text) for w in all_widgets)
    assert any(isinstance(w, widgets.Dropdown) for w in all_widgets)
    assert any(isinstance(w, widgets.DatePicker) for w in all_widgets)
    assert any(isinstance(w, widgets.FileUpload) for w in all_widgets)
    assert any(isinstance(w, widgets.Checkbox) for w in all_widgets)
    assert callable(getattr(tab, "refresh", None))


def test_callbacks_actualizacion_funcionan_con_bd_temporal(
    settings: Settings, services: SimpleNamespace, session: Session
) -> None:
    CashService(session).add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, tzinfo=UTC),
            amount_eur=Decimal("300.00"),
            direction="incoming",
            description="Efectivo inicial",
        )
    )
    session.commit()
    tab = build_dashboard(settings)

    tab.refresh()
    _button(tab, "Actualizar").click()
    _button(tab, "Filtrar").click()
    _button(tab, "Actualizar efectivo").click()
    _button(tab, "Listar").click()
    assert any("300.00" in w.value for w in _walk(tab) if isinstance(w, widgets.HTML))

    _by_description(tab, widgets.Text, "EUR").value = "120.50"
    _by_description(tab, widgets.Text, "Cantidad").value = "120.500000"
    _by_description(tab, widgets.Text, "Descripción").value = "Alta desde el tablero"
    _button(tab, "Dar de alta").click()
    session.expire_all()
    created = session.scalars(
        select(Operation).where(Operation.description == "Alta desde el tablero")
    ).all()
    assert len(created) == 1
    assert created[0].eur_amount == Decimal("120.50")

    _by_description(tab, widgets.Text, "Operación ID").value = created[0].id
    _by_description(tab, widgets.Dropdown, "Clasificación").value = "manual_review"
    _button(tab, "Cambiar clasificación").click()
    session.expire_all()
    assert session.get(Operation, created[0].id).tax_classification == "manual_review"
    assert session.scalars(select(AuditLog)).all()

    _by_description(tab, widgets.Text, "Importe EUR").value = "250.75"
    _button(tab, "Añadir movimiento").click()
    assert services.cash.cash_balance() == Decimal("550.75")

    upload = _by_description(tab, widgets.FileUpload, "Seleccionar")
    upload.value = (
        {
            "name": "nota.txt",
            "type": "text/plain",
            "size": 12,
            "content": memoryview(b"hola tablero\n"),
            "last_modified": datetime.now(UTC),
        },
    )
    _button(tab, "Subir").click()
    session.expire_all()
    docs = session.scalars(select(Document)).all()
    assert len(docs) == 1
    doc_id = docs[0].id
    _by_description(tab, widgets.Text, "Documento ID").value = doc_id
    _button(tab, "Descargar / vista previa").click()
    _by_description(tab, widgets.Checkbox, "Confirmo eliminación").value = True
    _button(tab, "Eliminar").click()
    session.expire_all()
    assert session.get(Document, doc_id) is None


def test_show_dashboard_devuelve_tab(settings: Settings) -> None:
    from crypto_manager.ui import show_dashboard

    tab = show_dashboard(settings)
    assert isinstance(tab, widgets.Tab)
    assert len(tab.children) == 8
