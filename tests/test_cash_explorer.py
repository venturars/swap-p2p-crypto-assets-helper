"""Explorador de efectivo: interacción de la UI, presentación y cuaderno.

Los widgets se prueban sin navegador: se localizan en el árbol de ``build_cash_explorer`` y se
disparan con ``click()`` o asignando ``value``. El servicio real lee la base de pruebas. Los
cálculos y las reglas de negocio están en ``test_cash_service.py``.
"""

from __future__ import annotations

import ast
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import ipywidgets as widgets
import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, CashMovement
from crypto_manager.operations.schemas import CashMovementCreate
from crypto_manager.operations.service import CashService
from crypto_manager.ui import cash_explorer
from crypto_manager.ui.cash_explorer import (
    render_cash_balance,
    render_cash_summary,
    render_error,
    render_movement_detail,
    render_movements,
)


def _walk(widget: widgets.Widget):
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _by_description(root: widgets.Widget, cls: type, description: str) -> Any:
    for widget in _walk(root):
        if isinstance(widget, cls) and widget.description == description:
            return widget
    raise AssertionError(f"No se encontró {cls.__name__} con descripción {description!r}")


def _all_by_description(root: widgets.Widget, cls: type, description: str) -> list[Any]:
    return [
        widget
        for widget in _walk(root)
        if isinstance(widget, cls) and widget.description == description
    ]


def _button(root: widgets.Widget, label: str) -> widgets.Button:
    for widget in _walk(root):
        if isinstance(widget, widgets.Button) and widget.description == label:
            return widget
    raise AssertionError(f"No se encontró botón {label!r}")


def _html(root: widgets.Widget) -> str:
    return "".join(w.value for w in _walk(root) if isinstance(w, widgets.HTML))


def _alta(
    session: Session,
    *,
    occurred_at: datetime,
    amount: str,
    direction: str,
    counterparty: str | None = None,
    description: str | None = None,
) -> int:
    movement = CashService(session).add_movement(
        CashMovementCreate(
            occurred_at=occurred_at,
            amount_eur=Decimal(amount),
            direction=direction,
            counterparty_reference=counterparty,
            description=description,
        )
    )
    session.commit()  # el cuaderno abre sesión propia y solo ve filas confirmadas
    return movement.id


def _contar_movimientos(session: Session) -> int:
    session.expire_all()
    return len(session.scalars(select(CashMovement)).all())


def _auditoria_update(session: Session, mov_id: int) -> list[AuditLog]:
    session.expire_all()
    return list(
        session.scalars(
            select(AuditLog)
            .where(
                AuditLog.entity_type == "cash_movement",
                AuditLog.entity_id == str(mov_id),
                AuditLog.action == "update",
            )
            .order_by(AuditLog.id)
        ).all()
    )


def _rellenar_alta(
    viewer: widgets.Widget,
    *,
    fecha: str,
    importe: str,
    sentido: str,
    referencia: str = "",
) -> None:
    _by_description(viewer, widgets.Text, "Fecha").value = fecha
    _by_description(viewer, widgets.Text, "Importe EUR").value = importe
    _all_by_description(viewer, widgets.Dropdown, "Sentido")[1].value = sentido
    _by_description(viewer, widgets.Text, "Referencia").value = referencia


# --- Saldo, resumen y alta ---


def test_alta_actualiza_lista_resumen_y_saldo(settings: Settings, session: Session) -> None:
    # Escenario 2: una salida de 0.10 con fecha y referencia; saldo 90.15 pasa a 90.05.
    _alta(
        session,
        occurred_at=datetime(2026, 6, 9, 12, 0, tzinfo=UTC),
        amount="100.10",
        direction="incoming",
    )
    _alta(
        session,
        occurred_at=datetime(2026, 6, 9, 12, 0, tzinfo=UTC),
        amount="20.05",
        direction="incoming",
    )
    _alta(
        session,
        occurred_at=datetime(2026, 6, 9, 12, 0, tzinfo=UTC),
        amount="30.00",
        direction="outgoing",
    )
    viewer = cash_explorer.build_cash_explorer(settings)
    assert "Saldo de efectivo EUR:</strong> 90.15" in _html(viewer)

    _rellenar_alta(
        viewer,
        fecha="2026-06-10",
        importe="0.10",
        sentido="outgoing",
        referencia="Ferretería Ejemplo",
    )
    _button(viewer, "Guardar movimiento").click()

    html = _html(viewer)
    assert "Movimiento registrado." in html
    assert "Saldo de efectivo EUR:</strong> 90.05" in html
    assert "Ferretería Ejemplo" in html
    assert "<td>0.10</td>" in html
    assert _contar_movimientos(session) == 4


def test_saldo_negativo_se_muestra_con_signo_menos() -> None:
    # CB-08 en la presentación: el saldo negativo lleva signo menos.
    assert "-10.00" in render_cash_balance(Decimal("-10.00"))


def test_sin_movimientos_muestra_estado_vacio(settings: Settings) -> None:
    # CB-07: estado vacío, saldo 0.00 y recuento 0.
    viewer = cash_explorer.build_cash_explorer(settings)

    html = _html(viewer)
    assert "No hay movimientos de efectivo que cumplan los criterios." in html
    assert "Saldo de efectivo EUR:</strong> 0.00" in html
    assert "<td>0</td>" in html


def test_resumen_presenta_totales_con_recuento() -> None:
    html = render_cash_summary(
        {
            "incoming": Decimal("120.15"),
            "outgoing": Decimal("30.00"),
            "net": Decimal("90.15"),
            "count": 3,
        }
    )
    assert "<td>120.15</td><td>30.00</td><td>90.15</td><td>3</td>" in html


# --- Corrección y ficha ---


def test_correccion_desde_el_cuaderno(settings: Settings, session: Session) -> None:
    # Escenario 3: la corrección se hace en el cuaderno y deja update con motivo.
    mov_id = _alta(
        session,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="50.00",
        direction="incoming",
        counterparty="Cliente Ejemplo",
    )
    viewer = cash_explorer.build_cash_explorer(settings)
    _by_description(viewer, widgets.Dropdown, "Movimiento").value = mov_id
    _button(viewer, "Corregir seleccionado").click()
    assert f"Corregir movimiento {mov_id}" in _html(viewer)

    _by_description(viewer, widgets.Text, "Importe EUR").value = "55.00"
    _by_description(viewer, widgets.Text, "Motivo").value = "Importe revisado"
    _button(viewer, "Guardar corrección").click()

    html = _html(viewer)
    assert "Corrección registrada." in html
    assert "Saldo de efectivo EUR:</strong> 55.00" in html
    actualizaciones = _auditoria_update(session, mov_id)
    assert len(actualizaciones) == 1
    assert Decimal(str(actualizaciones[0].before_json["amount_eur"])) == Decimal("50.00")
    assert Decimal(str(actualizaciones[0].after_json["amount_eur"])) == Decimal("55.00")
    assert actualizaciones[0].reason == "Importe revisado"


def test_ficha_muestra_importe_exacto(settings: Settings, session: Session) -> None:
    # Escenario 6: la ficha muestra todos los campos y el importe exacto.
    mov_id = _alta(
        session,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="12.30",
        direction="outgoing",
        counterparty="Ferretería Ejemplo",
        description="Material",
    )
    viewer = cash_explorer.build_cash_explorer(settings)
    _by_description(viewer, widgets.Dropdown, "Movimiento").value = mov_id

    html = _html(viewer)
    assert "Importe EUR</div>" in html
    assert "12.30 EUR" in html
    for valor in ("Ferretería Ejemplo", "Material", "salida"):
        assert valor in html
    # RF-10: la ficha no muestra recibo ni notas.
    assert "Número de recibo" not in html
    assert "Notas" not in html
    assert "Fecha de alta" in html
    assert "Última actualización" in html


def test_ficha_sin_alta_muestra_guion() -> None:
    # RF-07: sin asiento create, la fecha de alta muestra «—».
    fila = {
        "id": 1,
        "occurred_at": datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        "created_at": None,
        "amount_eur": Decimal("0.10"),
        "direction": "outgoing",
        "counterparty_reference": None,
        "description": None,
        "operation_id": None,
        "document_id": None,
        "updated_at": datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
    }
    html = render_movement_detail(fila)
    assert re.search(
        r'Fecha de alta</div><div class="cm-detail-value">—</div>',
        html,
    )


def test_ficha_con_alta_muestra_fecha_en_madrid() -> None:
    fila = {
        "id": 1,
        "occurred_at": datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        "created_at": datetime(2026, 3, 1, 10, 0, tzinfo=UTC),
        "amount_eur": Decimal("0.10"),
        "direction": "incoming",
        "counterparty_reference": "Ana",
        "description": None,
        "operation_id": None,
        "document_id": None,
        "updated_at": datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
    }
    assert "2026-03-01 11:00" in render_movement_detail(fila)


# --- Validación de formulario y errores ---


def test_fecha_no_valida_no_escribe(settings: Settings, session: Session) -> None:
    # CB-02: una fecha fuera de AAAA-MM-DD se rechaza sin escribir ni repetir el valor.
    viewer = cash_explorer.build_cash_explorer(settings)
    _rellenar_alta(viewer, fecha="2026-13-45", importe="10", sentido="incoming")
    _button(viewer, "Guardar movimiento").click()

    html = _html(viewer)
    assert "Error al guardar el movimiento" in html
    assert "2026-13-45" not in html
    assert _contar_movimientos(session) == 0


def test_importe_no_valido_no_escribe(settings: Settings, session: Session) -> None:
    # CB-01 en la UI: un importe no numérico no escribe y no se repite.
    viewer = cash_explorer.build_cash_explorer(settings)
    _rellenar_alta(viewer, fecha="2026-06-10", importe="abc", sentido="incoming")
    _button(viewer, "Guardar movimiento").click()

    html = _html(viewer)
    assert "Importe no válido" in html
    assert "abc" not in html
    assert _contar_movimientos(session) == 0


def test_error_saneado_no_repite_valores(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # CB-09: el error de validación no repite importe ni referencia; el fallo inesperado
    # se sanea y no deja cifras ni listas parciales.
    viewer = cash_explorer.build_cash_explorer(settings)
    _rellenar_alta(
        viewer,
        fecha="2026-06-10",
        importe="-5.55",
        sentido="incoming",
        referencia="Ref-secreta-9",
    )
    _button(viewer, "Guardar movimiento").click()
    html = _html(viewer)
    assert "Error al guardar el movimiento" in html
    assert "amount_eur" in html
    assert "5.55" not in html
    assert "Ref-secreta-9" not in html
    assert _contar_movimientos(session) == 0

    secreto = "api_key=clave-secreta-123"

    def _falla(self: CashService, flt: Any = None) -> None:
        raise RuntimeError(f"Fallo al leer efectivo con {secreto}")

    monkeypatch.setattr(CashService, "list_rows", _falla)
    viewer = cash_explorer.build_cash_explorer(settings)
    html = _html(viewer)
    assert "No se pudo aplicar el filtro. Revisa los datos y vuelve a intentarlo." in html
    assert "clave-secreta-123" not in html
    assert 'cm-card-title">Resumen' not in html
    assert "<td>" not in html


def test_error_sqlalchemy_no_filtra_parametros_de_la_fila(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # RNF-08 y CB-09: SQLAlchemy incluye los valores de la fila en [parameters: …]; la UI no
    # muestra ese texto ni el original, solo un mensaje genérico.
    valor = "Ref-sql-7-secreta"
    original = OperationalError(
        "SELECT cash_movements.id FROM cash_movements WHERE counterparty_reference = ?",
        {"p1": valor},
        Exception("disk I/O error"),
    )

    def _falla(self: CashService, flt: Any = None) -> None:
        raise original

    monkeypatch.setattr(CashService, "list_rows", _falla)
    viewer = cash_explorer.build_cash_explorer(settings)
    html = _html(viewer)
    assert "No se pudo aplicar el filtro. Revisa los datos y vuelve a intentarlo." in html
    assert valor not in html
    assert "[parameters" not in html
    assert "disk I/O error" not in html
    assert 'cm-card-title">Resumen' not in html


def test_error_de_validacion_no_repite_el_valor() -> None:
    with pytest.raises(ValidationError) as error:
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
            amount_eur=Decimal("-5.55"),
            direction="incoming",
            counterparty_reference="X" * 300,
        )
    texto = render_error(error.value, "guardar el movimiento")
    assert "counterparty_reference" in texto
    assert "amount_eur" in texto
    assert "5.55" not in texto
    assert "X" * 300 not in texto


def test_render_error_generico_usa_texto_exacto_por_accion() -> None:
    # RNF-08 y CB-09: cualquier excepción que no sea de dominio ni de validación muestra
    # exactamente el aviso genérico, con la acción indicada y sin el texto original.
    original = RuntimeError("valor secreto Ref-exacta-1 en [parameters: {'p1': 'x'}]")
    texto = render_error(original, "guardar el movimiento")
    assert "No se pudo guardar el movimiento. Revisa los datos y vuelve a intentarlo." in texto
    assert "Ref-exacta-1" not in texto
    assert "[parameters" not in texto
    assert "Error al" not in texto


def test_rango_invertido_no_muestra_resultados_parciales(
    settings: Settings, session: Session
) -> None:
    # Escenario 5 en la UI: error de filtro y ni lista ni resumen parciales.
    _alta(
        session,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
        description="Dentro",
    )
    viewer = cash_explorer.build_cash_explorer(settings)
    assert 'cm-card-title">Resumen' in _html(viewer)

    _by_description(viewer, widgets.Text, "Desde").value = "2026-06-11"
    _by_description(viewer, widgets.Text, "Hasta").value = "2026-06-10"
    _button(viewer, "Aplicar filtros").click()

    html = _html(viewer)
    assert "Error al aplicar el filtro" in html
    assert 'cm-card-title">Resumen' not in html
    assert "<td>" not in html


def test_fecha_de_filtro_no_valida_muestra_error(settings: Settings, session: Session) -> None:
    _alta(
        session,
        occurred_at=datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        amount="1.00",
        direction="incoming",
    )
    viewer = cash_explorer.build_cash_explorer(settings)

    _by_description(viewer, widgets.Text, "Desde").value = "10/06/2026"
    _button(viewer, "Aplicar filtros").click()

    html = _html(viewer)
    assert "Error al aplicar el filtro" in html
    assert "10/06/2026" not in html
    assert "<td>" not in html


# --- Lista y paginación ---


def test_lista_pagina_de_diez(settings: Settings, session: Session) -> None:
    # Escenario 7: 12 movimientos, páginas de 10 y 2, sin repetidos ni saltos.
    for dia in range(1, 13):
        _alta(
            session,
            occurred_at=datetime(2026, 6, dia, 12, 0, tzinfo=UTC),
            amount="1.00",
            direction="incoming",
            description=f"Mov {dia:02d}",
        )
    viewer = cash_explorer.build_cash_explorer(settings)

    primera = _html(viewer)
    assert "Página 1 de 2 · 12 movimientos" in primera
    paginas = [re.findall(r"<td>(Mov \d{2})</td>", primera)]
    assert len(paginas[0]) == 10

    _button(viewer, "»").click()
    segunda = _html(viewer)
    assert "Página 2 de 2" in segunda
    paginas.append(re.findall(r"<td>(Mov \d{2})</td>", segunda))
    assert len(paginas[1]) == 2

    todos = paginas[0] + paginas[1]
    assert len(set(todos)) == 12
    assert todos == [f"Mov {dia:02d}" for dia in range(12, 0, -1)]


def test_lista_pagina_renderiza_como_maximo_diez() -> None:
    filas = [
        {
            "occurred_at": datetime(2026, 6, dia, 12, 0, tzinfo=UTC),
            "direction": "incoming",
            "amount_eur": Decimal("1.00"),
            "counterparty_reference": None,
            "description": f"Fila {dia}",
        }
        for dia in range(1, 13)
    ]
    html = render_movements(filas)
    assert html.count("<td>Fila") == 10


def test_orden_de_secciones_del_explorador(settings: Settings) -> None:
    viewer = cash_explorer.build_cash_explorer(settings)
    titulos = [
        hijo.value
        for hijo in viewer.children
        if isinstance(hijo, widgets.HTML) and hijo.value.startswith("<h4>")
    ]
    assert titulos == [
        "<h4>Movimientos</h4>",
        "<h4>Detalle del movimiento</h4>",
        "<h4>Alta y corrección</h4>",
        "<h4>Nuevo movimiento</h4>",
    ]
    # Saldo y resumen van antes del bloque de movimientos.
    hijos = list(viewer.children)
    indice_movimientos = hijos.index(
        next(h for h in hijos if isinstance(h, widgets.HTML) and h.value == "<h4>Movimientos</h4>")
    )
    assert "Saldo de efectivo EUR:" in hijos[indice_movimientos - 2].value
    assert 'cm-card-title">Resumen' in hijos[indice_movimientos - 1].value


def test_filtros_agrupados_con_la_regla_de_campo_del_tema(settings: Settings) -> None:
    viewer = cash_explorer.build_cash_explorer(settings)
    grupo = next(h for h in _walk(viewer) if "cm-filter-group" in h._dom_classes)
    filas = [h for h in grupo.children if "cm-filter-row" in h._dom_classes]
    assert len(filas) == 3
    campos = [c for fila in filas for c in fila.children if "cm-filter-field" in c._dom_classes]
    assert len(campos) == 4
    assert all(c.style.description_width == "110px" for c in campos)


def test_paginacion_numerada_resalta_la_pagina_activa(settings: Settings, session: Session) -> None:
    for dia in range(1, 13):
        _alta(
            session,
            occurred_at=datetime(2026, 6, dia, 12, 0, tzinfo=UTC),
            amount="1.00",
            direction="incoming",
        )
    viewer = cash_explorer.build_cash_explorer(settings)
    grupo = next(h for h in _walk(viewer) if "cm-join" in h._dom_classes)
    activa = [b for b in grupo.children if "cm-join-active" in b._dom_classes]
    assert [b.description for b in activa] == ["1"]
    assert [b.description for b in grupo.children] == ["«", "1", "2", "»"]
    assert grupo.children[0].disabled
    assert not grupo.children[-1].disabled

    _button(viewer, "2").click()
    grupo = next(h for h in _walk(viewer) if "cm-join" in h._dom_classes)
    assert [b.description for b in grupo.children if "cm-join-active" in b._dom_classes] == ["2"]
    assert not grupo.children[0].disabled
    assert grupo.children[-1].disabled


# --- Cuaderno, importaciones y estructura ---


def test_ui_no_importa_modelos_ni_banking() -> None:
    ruta = Path(cash_explorer.__file__)
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    modulos: list[str] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            modulos.extend(alias.name for alias in nodo.names)
        elif isinstance(nodo, ast.ImportFrom) and nodo.module:
            modulos.append(nodo.module)

    prohibidos = ("crypto_manager.models", "crypto_manager.blockchain", "crypto_manager.banking")
    for modulo in modulos:
        assert not modulo.startswith(prohibidos), f"cash_explorer.py importa {modulo}"
        assert modulo.split(".")[0] != "web3", "cash_explorer.py importa web3"


def test_cuaderno_explorador_tiene_una_celda_de_arranque() -> None:
    ruta = Path(cash_explorer.__file__).with_suffix(".ipynb")
    cuaderno = json.loads(ruta.read_text(encoding="utf-8"))
    fuentes = [
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "code"
    ]
    arranques = [f for f in fuentes if "show_cash_explorer()" in f]
    assert arranques, "El cuaderno debe tener una celda que llame a show_cash_explorer()"
    assert "from crypto_manager.ui import show_cash_explorer" in arranques[0]


def test_cuaderno_explorador_no_pide_credenciales_ni_red() -> None:
    # RNF-03: las celdas de código no llaman a red ni piden credenciales.
    ruta = Path(cash_explorer.__file__).with_suffix(".ipynb")
    cuaderno = json.loads(ruta.read_text(encoding="utf-8"))
    codigo = "".join(
        "".join(celda["source"]) for celda in cuaderno["cells"] if celda["cell_type"] == "code"
    )
    for prohibido in ("getpass", "requests", "http://", "https://"):
        assert prohibido not in codigo, prohibido


def test_importes_de_la_lista_son_decimal_sin_float() -> None:
    # RNF-01: el importe se muestra tal cual lo devuelve el servicio, en Decimal.
    fila = {
        "occurred_at": datetime(2026, 6, 10, 12, 0, tzinfo=UTC),
        "direction": "outgoing",
        "amount_eur": Decimal("0.10"),
        "counterparty_reference": "Ana",
        "description": None,
    }
    assert "<td>0.10</td>" in render_movements([fila])


def test_fecha_de_la_lista_es_dia_de_madrid() -> None:
    # Medianoche UTC del día 10 cae en el mismo día de Madrid.
    fila = {
        "occurred_at": datetime(2026, 6, 10, 0, 0, tzinfo=UTC),
        "direction": "incoming",
        "amount_eur": Decimal("1.00"),
        "counterparty_reference": None,
        "description": None,
    }
    assert "<td>2026-06-10</td>" in render_movements([fila])


# --- Botón «Hoy», descripción multilínea y formulario sin recibo ni notas (RF-08 a RF-10) ---


def test_boton_hoy_rellena_la_fecha_del_dia_en_madrid(settings: Settings) -> None:
    # Escenario 8: «Hoy» pone la fecha de hoy en Europe/Madrid, en formato AAAA-MM-DD.
    viewer = cash_explorer.build_cash_explorer(settings)
    _by_description(viewer, widgets.Text, "Fecha").value = "2020-01-01"
    _button(viewer, "Hoy").click()
    esperado = datetime.now(ZoneInfo("Europe/Madrid")).date().isoformat()
    assert _by_description(viewer, widgets.Text, "Fecha").value == esperado


def test_descripcion_es_area_de_texto_multilinea(settings: Settings) -> None:
    # RF-09: la descripción se escribe en un área de varias líneas.
    viewer = cash_explorer.build_cash_explorer(settings)
    assert _by_description(viewer, widgets.Textarea, "Descripción").rows == 4
    assert _all_by_description(viewer, widgets.Text, "Descripción") == []


def test_formulario_y_ficha_sin_recibo_ni_notas(settings: Settings, session: Session) -> None:
    # RF-10 y escenario 9: el formulario no tiene recibo ni notas, y el alta se registra.
    viewer = cash_explorer.build_cash_explorer(settings)
    campos = {
        w.description
        for w in _walk(viewer)
        if isinstance(w, widgets.Text | widgets.Textarea | widgets.Dropdown)
    }
    assert "Recibo" not in campos
    assert "Notas" not in campos
    _rellenar_alta(viewer, fecha="2026-06-10", importe="5.00", sentido="incoming")
    _button(viewer, "Guardar movimiento").click()
    assert _contar_movimientos(session) == 1
