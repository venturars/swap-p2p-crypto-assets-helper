"""Retirada del origen de los movimientos bancarios: migración, filtro, ficha, lista y explorador.

Las bases son SQLite temporales de la fixture ``settings``. La sincronización AIS usa el HTTP
simulado de ``test_enable_banking``; ninguna prueba toca ``data/app.db`` ni la red.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from Crypto.PublicKey import RSA
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_enable_banking import _http_with_session

from crypto_manager.banking.enable_banking import EnableBankingProvider, _fingerprint
from crypto_manager.config.settings import Settings
from crypto_manager.models import BankAccount, BankTransaction
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.schemas import BankTransactionFilter
from crypto_manager.operations.service import BankSyncService
from crypto_manager.ui import bank_explorer
from crypto_manager.ui.bank_explorer import render_transaction_detail, render_transactions
from crypto_manager.ui.theme import CSS

ROOT = Path(__file__).resolve().parents[1]
PREVIA = "e7c4b2a9d310"
HEAD = "d8f3a6c2e917"
RETIRADAS = {"provider", "provider_tx_id", "source_file", "source_format"}
INDICE_RETIRADO = "uq_bank_transactions_account_provider_tx"
PDF = b"%PDF-1.4\n%%EOF\n"


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "src/crypto_manager/migrations"))
    cfg.set_main_option("path_separator", "os")
    return cfg


def _engine(settings: Settings) -> sa.Engine:
    return sa.create_engine(settings.database_url)


def _columnas(engine: sa.Engine) -> set[str]:
    return {c["name"] for c in sa.inspect(engine).get_columns("bank_transactions")}


def _indices(engine: sa.Engine) -> dict[str, dict[str, Any]]:
    return {i["name"]: i for i in sa.inspect(engine).get_indexes("bank_transactions")}


def _version(engine: sa.Engine) -> str:
    with engine.connect() as conn:
        return conn.execute(sa.text("SELECT version_num FROM alembic_version")).scalar_one()


def _sembrar_previa(settings: Settings) -> list[tuple[Any, ...]]:
    """Base en la revisión anterior con una cuenta AIS y dos movimientos con origen."""
    command.upgrade(_config(), PREVIA)
    eng = _engine(settings)
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO bank_accounts (id, provider, external_account_id, name, currency,"
                    " is_active, created_at) VALUES (1, 'enable_banking',"
                    " 'hash-acc-1', 'Revolut EUR', 'EUR', 1, '2026-06-01T00:00:00')"
                )
            )
            for tx_id, fingerprint, amount, direction in (
                (1, "fp-ingreso", "1500.50", "incoming"),
                (2, "fp-salida", "-200.25", "outgoing"),
            ):
                conn.execute(
                    sa.text(
                        "INSERT INTO bank_transactions (id, account_id, provider, provider_tx_id,"
                        " booking_date, amount_eur, currency, status, direction, fingerprint,"
                        " source_file, source_format, is_duplicate, imported_at, updated_at, created_at)"
                        " VALUES (:id, 1, 'enable_banking', :ref, '2026-06-10', :amount, 'EUR',"
                        " 'completed', :direction, :fp, 'extracto.csv', 'csv', 0,"
                        " '2026-06-10T00:00:00', '2026-06-10T00:00:00', '2026-06-10T00:00:00')"
                    ),
                    {
                        "id": tx_id,
                        "ref": f"ref-{tx_id}",
                        "amount": amount,
                        "direction": direction,
                        "fp": fingerprint,
                    },
                )
        with eng.connect() as conn:
            return [
                tuple(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT id, fingerprint, amount_eur, booking_date FROM bank_transactions"
                        " ORDER BY id"
                    )
                ).fetchall()
            ]
    finally:
        eng.dispose()


def _cfg_ais(settings: Settings, tmp_path: Path) -> Settings:
    key = RSA.generate(2048)
    key_path = tmp_path / "app-private.key"
    key_path.write_bytes(key.export_key("PEM"))
    key_path.chmod(0o600)
    return settings.model_copy(
        update={
            "enable_banking_app_id": "app-1234",
            "enable_banking_private_key_path": key_path,
        }
    )


def _walk(widget: widgets.Widget):
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _html(root: widgets.Widget) -> str:
    return "".join(w.value for w in _walk(root) if isinstance(w, widgets.HTML))


def _valores_ficha(detail: str) -> list[str]:
    return re.findall(r'cm-detail-value[^"]*"[^>]*>([^<]*)<', detail)


def _etiquetas_ficha(detail: str) -> list[str]:
    return re.findall(r'cm-detail-label">([^<]*)<', detail)


def _fila_completa() -> dict[str, Any]:
    return {
        "booking_date": date(2026, 6, 1),
        "value_date": date(2026, 6, 2),
        "direction": "outgoing",
        "amount_eur": Decimal("-3.76"),
        "currency": "EUR",
        "status": "completed",
        "counterparty_name": "Ejemplo",
        "counterparty_iban_masked": "ES** **** **** **** 1332",
        "reference": "REF-77",
        "description": "Cena",
        "classification": "gasto",
        "operation_id": "op-123",
    }


def _movimiento(
    session: Session,
    *,
    fingerprint: str,
    description: str = "Cena",
    counterparty: str = "Ana",
    reference: str | None = None,
    amount: str = "10.00",
) -> int:
    cuenta = session.scalars(select(BankAccount)).first()
    if cuenta is None:
        cuenta = BankAccount(provider="revolut", name="Cuenta de prueba")
        session.add(cuenta)
        session.flush()
    tx = BankTransaction(
        account_id=cuenta.id,
        booking_date=date(2026, 6, 1),
        description=description,
        counterparty_name=counterparty,
        reference=reference,
        amount_eur=Decimal(amount),
        currency="EUR",
        status="completed",
        direction="incoming",
        fingerprint=fingerprint,
    )
    session.add(tx)
    session.flush()
    return tx.id


# --- Migración y modelo ---


def test_migracion_retira_origen_y_conserva_el_resto(settings: Settings) -> None:
    # Escenario 1 y RF-01, RF-02: sin las cuatro columnas, con el resto y los mismos datos.
    antes = _sembrar_previa(settings)
    eng = _engine(settings)
    try:
        assert RETIRADAS <= _columnas(eng)

        command.upgrade(_config(), "head")

        columnas = _columnas(eng)
        assert not (RETIRADAS & columnas)
        assert "import_batch_id" in columnas
        assert {"booking_date", "amount_eur", "fingerprint", "raw_payload"} <= columnas
        indices = _indices(eng)
        assert INDICE_RETIRADO not in indices
        assert indices["uq_bank_transactions_fingerprint"]["unique"]
        with eng.connect() as conn:
            despues = [
                tuple(r)
                for r in conn.execute(
                    sa.text(
                        "SELECT id, fingerprint, amount_eur, booking_date FROM bank_transactions"
                        " ORDER BY id"
                    )
                ).fetchall()
            ]
        assert despues == antes
        assert _version(eng) == HEAD
    finally:
        eng.dispose()


def test_bank_transactions_sin_campos_de_origen() -> None:
    # RGPD-01 y RF-01: el modelo ya no declara las cuatro columnas ni su índice único.
    columnas = set(BankTransaction.__table__.columns.keys())
    assert not (RETIRADAS & columnas)
    assert "import_batch_id" in columnas
    assert INDICE_RETIRADO not in {i.name for i in BankTransaction.__table__.indexes}


def test_migracion_sobre_base_vacia(settings: Settings) -> None:
    # CB-03: sin movimientos, la migración se aplica y la tabla queda vacía.
    command.upgrade(_config(), PREVIA)
    command.upgrade(_config(), "head")
    eng = _engine(settings)
    try:
        assert not (RETIRADAS & _columnas(eng))
        with eng.connect() as conn:
            assert conn.execute(sa.text("SELECT COUNT(*) FROM bank_transactions")).scalar_one() == 0
        assert _version(eng) == HEAD
    finally:
        eng.dispose()


def test_bajada_recrea_columnas_e_indice(settings: Settings) -> None:
    # Escenario 8 y RNF-02: la bajada vuelve a crear las columnas y el índice; provider queda
    # como «desconocido» porque el origen borrado no se recupera.
    _sembrar_previa(settings)
    cfg = _config()
    command.upgrade(cfg, "head")
    command.downgrade(cfg, PREVIA)
    eng = _engine(settings)
    try:
        assert RETIRADAS <= _columnas(eng)
        indice = _indices(eng)[INDICE_RETIRADO]
        assert indice["unique"]
        assert indice["column_names"] == ["account_id", "provider_tx_id"]
        with eng.connect() as conn:
            proveedores = conn.execute(
                sa.text("SELECT DISTINCT provider FROM bank_transactions")
            ).scalars()
            assert list(proveedores) == ["desconocido"]
        assert _version(eng) == PREVIA
    finally:
        eng.dispose()


# --- Filtro y búsqueda ---


def test_filtro_con_provider_se_rechaza(settings: Settings, session: Session) -> None:
    # CB-04 y RF-04: el modelo de filtro no tiene proveedor; el error es de validación.
    assert "provider" not in BankTransactionFilter.model_fields
    with pytest.raises(ValidationError) as error:
        BankTransactionFilter(provider="enable_banking")
    assert not isinstance(error.value, DomainError)


def test_filtro_sin_proveedor_y_busqueda_sin_origen(settings: Settings, session: Session) -> None:
    # Escenario 3 y CB-05: el texto busca en descripción, contraparte y referencia, no en origen.
    _movimiento(session, fingerprint="fp-filtro", reference="REF-77")
    session.commit()
    service = BankSyncService(session, settings)

    assert len(service.list_transactions(BankTransactionFilter(text="Cena"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(text="Ana"))) == 1
    assert len(service.list_transactions(BankTransactionFilter(text="REF-77"))) == 1
    assert service.list_transactions(BankTransactionFilter(text="enable_banking")) == []
    assert service.list_transactions(BankTransactionFilter(text="fp-filtro")) == []


# --- Ficha y lista ---


def test_ficha_en_cuadricula_sin_origen_ni_proveedor() -> None:
    # Escenario 4, RF-05, RF-06 y RF-07: tarjeta con cuadrícula, importe a la izquierda y sin origen.
    fila = _fila_completa()
    fila["counterparty_name"] = "<b>Ejemplo</b>"
    detail = render_transaction_detail(fila)

    assert 'class="cm-card"' in detail
    assert 'class="cm-detail"' in detail
    assert "<p" not in detail
    assert _etiquetas_ficha(detail) == [
        "Fecha de registro",
        "Fecha de valor",
        "Sentido",
        "Importe EUR",
        "Estado",
        "Contraparte",
        "IBAN enmascarado",
        "Referencia",
        "Descripción",
        "Clasificación",
        "Operación vinculada",
    ]
    assert "cm-detail-amount" in detail
    assert "-3.76 EUR" in detail
    for retirado in ("Proveedor", "Identificador proveedor", "Origen"):
        assert retirado not in detail, retirado
    assert "&lt;b&gt;Ejemplo&lt;/b&gt;" in detail
    assert "<b>Ejemplo</b>" not in detail

    fuente = re.search(r"\n\.cm-detail-amount \{[^}]*\}", CSS)
    assert fuente is not None
    assert "font-family" in fuente.group(0)
    alineacion = re.search(r"\n\.cm-detail-value\.cm-detail-amount \{[^}]*\}", CSS)
    assert alineacion is not None
    assert "text-align: left" in alineacion.group(0)
    assert "text-align: right" not in CSS


def test_ficha_muestra_guion_en_campos_vacios() -> None:
    # CB-01: cada campo sin valor muestra «—»; los demás muestran su valor.
    fila = _fila_completa()
    for campo in (
        "value_date",
        "counterparty_name",
        "counterparty_iban_masked",
        "reference",
        "description",
        "classification",
        "operation_id",
    ):
        fila[campo] = None
    valores = _valores_ficha(render_transaction_detail(fila))

    assert valores[5:10] == ["—", "—", "—", "—", "—"]
    assert valores[1] == "—"
    assert valores[10] == "—"
    assert valores[0] == "2026-06-01"


def test_ficha_muestra_operacion_vinculada_o_guion() -> None:
    # CB-02: con operación vinculada muestra su identificador; sin vinculación, «—».
    vinculada = _valores_ficha(render_transaction_detail(_fila_completa()))
    assert vinculada[10] == "op-123"

    fila = _fila_completa()
    fila["operation_id"] = None
    sin_vincular = _valores_ficha(render_transaction_detail(fila))
    assert sin_vincular[10] == "—"


def test_lista_sin_columnas_de_origen_ni_adjuntos() -> None:
    # Escenario 5 y RF-08: solo Fecha, Sentido, Importe EUR, Contraparte y Descripción.
    fila = {
        "booking_date": date(2026, 6, 1),
        "direction": "incoming",
        "amount_eur": Decimal("10.00"),
        "counterparty_name": "Ana",
        "description": "Cena",
    }
    tabla = render_transactions([fila])

    assert re.findall(r"<th>([^<]*)</th>", tabla) == [
        "Fecha",
        "Sentido",
        "Importe EUR",
        "Contraparte",
        "Descripción",
    ]
    assert "Origen" not in tabla and "Adjuntos" not in tabla
    assert "2026-06-01" in tabla and "entrada" in tabla and "10.00" in tabla


# --- Explorador ---


def test_margen_entre_resumen_y_filtros_sin_mover_el_orden(
    settings: Settings, session: Session
) -> None:
    # Escenario 6 y RF-09: el resumen tiene margen inferior; el orden de bloques no cambia.
    _movimiento(session, fingerprint="fp-margen")
    session.commit()

    viewer = bank_explorer.build_bank_explorer(settings)
    hijos = list(viewer.children)
    resumen = next(
        w for w in hijos if isinstance(w, widgets.HTML) and "<h4>Resumen</h4>" in w.value
    )
    assert resumen.layout.margin == "0 0 16px 0"

    posicion = {
        "movimientos": hijos.index(
            next(
                w
                for w in hijos
                if isinstance(w, widgets.HTML) and w.value == "<h4>Movimientos</h4>"
            )
        ),
        "resumen": hijos.index(resumen),
        "filtros": next(
            i
            for i, w in enumerate(hijos)
            if isinstance(w, widgets.HBox)
            and any(
                isinstance(d, widgets.Dropdown) and d.description == "Sentido" for d in w.children
            )
        ),
        "detalle": hijos.index(
            next(
                w
                for w in hijos
                if isinstance(w, widgets.HTML) and w.value == "<h4>Detalle del movimiento</h4>"
            )
        ),
    }
    assert posicion["movimientos"] < posicion["resumen"] < posicion["filtros"] < posicion["detalle"]


def test_explorador_sin_controles_de_adjuntos_y_backend_intacto(
    settings: Settings, session: Session, services: Any
) -> None:
    # Escenario 7, RF-10 y RF-11: el explorador no ofrece adjuntos, pero DocumentService sigue
    # listando el documento vinculado a su movimiento.
    tx_id = _movimiento(session, fingerprint="fp-adjunto", counterparty="Ejemplo")
    doc = services.documents.upload(
        PDF, "justificante.pdf", category="justificante", bank_transaction_id=tx_id
    )
    session.commit()

    viewer = bank_explorer.build_bank_explorer(settings)

    assert not any(isinstance(w, widgets.FileUpload) for w in _walk(viewer))
    descripciones = [str(getattr(w, "description", "") or "") for w in _walk(viewer)]
    assert not any("adjunto" in d.lower() for d in descripciones)
    assert not any("justificante" in d.lower() for d in descripciones)
    assert "Detalle del movimiento" in _html(viewer)
    assert "Detalle y justificantes" not in _html(viewer)

    seleccion = next(
        w
        for w in _walk(viewer)
        if isinstance(w, widgets.Dropdown) and w.description == "Movimiento"
    )
    seleccion.value = seleccion.options[0][1]
    assert "justificante.pdf" not in _html(viewer)

    listados = services.documents.list_documents(bank_transaction_id=tx_id)
    assert [d.id for d in listados] == [doc.id]


def test_sincronizacion_repetida_no_duplica_tras_retirar_origen(
    settings: Settings, tmp_path: Path
) -> None:
    # Escenario 2 y RF-02: los movimientos de la base anterior conservan id, fingerprint e importe;
    # una sincronización AIS posterior los cuenta como duplicados.
    cfg = _cfg_ais(settings, tmp_path)
    http = _http_with_session()
    payload_1 = {
        "entry_reference": "ref-1",
        "booking_date": "2026-06-10",
        "value_date": "2026-06-10",
        "transaction_amount": {"currency": "EUR", "amount": "1500.50"},
        "credit_debit_indicator": "CRDT",
        "status": "BOOK",
        "debtor": {"name": "Ana"},
        "remittance_information": ["Pago P2P"],
    }
    payload_2 = {
        "entry_reference": "ref-2",
        "booking_date": "2026-06-11",
        "value_date": "2026-06-11",
        "transaction_amount": {"currency": "EUR", "amount": "200.25"},
        "credit_debit_indicator": "DEBT",
        "status": "BOOK",
        "creditor": {"name": "Carlos"},
        "remittance_information": [],
    }
    fp_1 = _fingerprint("enable_banking", "acc-1", payload_1, 0)
    fp_2 = _fingerprint("enable_banking", "acc-1", payload_2, 1)
    _sembrar_previa(settings)
    eng = _engine(settings)
    try:
        with eng.begin() as conn:
            conn.execute(
                sa.text("UPDATE bank_transactions SET fingerprint = :f WHERE id = 1"), {"f": fp_1}
            )
            conn.execute(
                sa.text("UPDATE bank_transactions SET fingerprint = :f WHERE id = 2"), {"f": fp_2}
            )
        antes = [
            tuple(r)
            for r in eng.connect()
            .execute(
                sa.text("SELECT id, fingerprint, amount_eur FROM bank_transactions ORDER BY id")
            )
            .fetchall()
        ]
        command.upgrade(_config(), "head")
    finally:
        eng.dispose()

    eng = _engine(settings)
    try:
        with Session(eng) as session:
            provider = EnableBankingProvider(cfg, session, http=http)
            provider.complete_authorization("code-from-callback")
            resultado = provider.sync_transactions(date(2026, 6, 1), date(2026, 6, 30))
            assert resultado["inserted"] == 0
            assert resultado["duplicates"] == 2
            session.commit()
            despues = [
                (r.id, r.fingerprint, r.amount_eur)
                for r in session.scalars(select(BankTransaction).order_by(BankTransaction.id)).all()
            ]
    finally:
        eng.dispose()
    assert despues == [(i, f, Decimal(str(a))) for i, f, a in antes]
    assert len(despues) == 2
