"""Carga segura de documentos, validaciones, path traversal, borrado e inventario."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.documents.service import DocumentService
from crypto_manager.models import AuditLog, Document, Operation
from crypto_manager.operations.schemas import OperationCreate
from crypto_manager.operations.service import OperationService

PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF\n"


def _audits(session: Session, doc_id: str) -> list[AuditLog]:
    session.flush()
    return list(
        session.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "document", AuditLog.entity_id == doc_id)
            .order_by(AuditLog.id)
        ).all()
    )


def _create_operation(session: Session) -> Operation:
    op = OperationService(session).create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at="2026-06-10T09:00:00Z",
            eur_amount="100.00",
        )
    )
    session.flush()
    return op


def test_upload_pdf_valido_guarda_nombre_unico_hash_tamano_y_audita(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    op = _create_operation(session)
    doc = services.documents.upload(
        PDF_BYTES,
        "justificante.pdf",
        operation_id=op.id,
        category="justificante",
        description="Comprobante de compra",
    )
    session.flush()
    assert doc.id and len(doc.id) == 36
    assert doc.original_filename == "justificante.pdf"
    assert doc.internal_filename.endswith(".pdf")
    assert doc.internal_filename != "justificante.pdf"
    assert len(doc.internal_filename) > 10
    assert doc.sha256 == hashlib.sha256(PDF_BYTES).hexdigest()
    assert doc.file_size == len(PDF_BYTES)
    assert doc.operation_id == op.id
    assert doc.storage_path == doc.internal_filename
    target = settings.documents_dir / doc.internal_filename
    assert target.is_file() and target.read_bytes() == PDF_BYTES
    entries = _audits(session, doc.id)
    assert len(entries) == 1
    assert entries[0].action == "create"
    assert entries[0].after_json is not None
    assert entries[0].after_json["sha256"] == doc.sha256


def test_dos_subidas_mismo_nombre_no_sobrescriben(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    first = services.documents.upload(PDF_BYTES, "repetido.pdf")
    second = services.documents.upload(PDF_BYTES + b"% segund %%EOF", "repetido.pdf")
    session.flush()
    assert first.id != second.id
    assert first.internal_filename != second.internal_filename
    assert (settings.documents_dir / first.internal_filename).is_file()
    assert (settings.documents_dir / second.internal_filename).is_file()
    assert (settings.documents_dir / first.internal_filename).read_bytes() == PDF_BYTES


@pytest.mark.parametrize(
    ("payload", "filename"),
    [
        (b"MZ\x90\x00binary", "malware.exe"),
        (b"", "vacio.pdf"),
        (b"NOT-A-PDF", "falso.pdf"),
        (PDF_BYTES, "../escapado.pdf"),
        (PDF_BYTES, "carpeta/fichero.pdf"),
        (PDF_BYTES, "..\\escapado.pdf"),
    ],
)
def test_upload_rechaza_entradas_invalidas(
    services: SimpleNamespace, filename: str, payload: bytes
) -> None:
    with pytest.raises(ValueError):
        services.documents.upload(payload, filename)


def test_upload_rechaza_tamano_superior_al_maximo(
    services: SimpleNamespace, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "max_document_size_bytes", 10)
    with pytest.raises(ValueError, match="tamaño máximo"):
        services.documents.upload(PDF_BYTES, "grande.pdf")


def test_resolve_path_rechaza_rutas_absolutas_y_traversal(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    doc = services.documents.upload(PDF_BYTES, "ruta.pdf")
    session.flush()
    assert services.documents.resolve_path(doc) == (settings.documents_dir / doc.internal_filename).resolve()
    for bad_path in ("/etc/passwd", "../otro.pdf", "sub/../../fuera.pdf"):
        doc.storage_path = bad_path
        with pytest.raises(ValueError):
            services.documents.resolve_path(doc)
    doc.storage_path = doc.internal_filename


def test_read_preview_txt_csv_y_read_bytes_pdf(
    services: SimpleNamespace, session: Session
) -> None:
    txt = services.documents.upload(b"Linea 1\nLinea 2\n", "notas.txt")
    csv = services.documents.upload(b"a,b\n1,2\n", "datos.csv")
    pdf = services.documents.upload(PDF_BYTES, "recibo.pdf")
    session.flush()
    assert services.documents.read_preview(txt) == "Linea 1\nLinea 2\n"
    assert services.documents.read_preview(csv) == "a,b\n1,2\n"
    assert services.documents.read_bytes(pdf) == PDF_BYTES
    with pytest.raises(ValueError):
        services.documents.read_preview(pdf)


def test_associate_unassociate_y_update_description_auditan(
    services: SimpleNamespace, session: Session
) -> None:
    op = _create_operation(session)
    doc = services.documents.upload(PDF_BYTES, "asociar.pdf")
    session.flush()
    services.documents.associate(doc.id, op.id, reason="Vincular justificante")
    assert doc.operation_id == op.id
    services.documents.update_description(
        doc.id, description="Descripción revisada", category="factura", reason="Corrección"
    )
    assert doc.description == "Descripción revisada"
    assert doc.category == "factura"
    services.documents.unassociate(doc.id, reason="Vínculo erróneo")
    assert doc.operation_id is None
    entries = _audits(session, doc.id)
    assert [e.action for e in entries] == ["create", "associate", "update", "unassociate"]
    assert entries[1].before_json is not None and entries[1].after_json is not None
    assert entries[1].before_json["operation_id"] is None
    assert entries[1].after_json["operation_id"] == op.id
    assert entries[3].before_json is not None and entries[3].after_json is not None
    assert entries[3].before_json["operation_id"] == op.id
    assert entries[3].after_json["operation_id"] is None


def test_delete_document_exige_confirmacion_y_deja_auditoria(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    doc = services.documents.upload(PDF_BYTES, "borrar.pdf")
    session.flush()
    doc_id = doc.id
    path = settings.documents_dir / doc.internal_filename
    with pytest.raises(ValueError, match="confirm_delete"):
        services.documents.delete_document(doc_id)
    session.flush()
    assert path.is_file()
    assert session.get(Document, doc_id) is not None
    assert all(e.action != "delete" for e in _audits(session, doc_id))

    services.documents.delete_document(doc_id, confirm_delete=True)
    session.flush()
    assert not path.exists()
    assert session.get(Document, doc_id) is None
    entries = _audits(session, doc_id)
    assert len(entries) == 2
    assert entries[1].action == "delete"
    assert entries[1].before_json is not None
    assert entries[1].before_json["original_filename"] == "borrar.pdf"
    assert entries[1].after_json is None


def test_inventory_rows_incluye_id_operation_id_y_sha256(
    services: SimpleNamespace, session: Session
) -> None:
    op = _create_operation(session)
    doc = services.documents.upload(PDF_BYTES, "inventario.pdf", operation_id=op.id)
    session.flush()
    rows = services.documents.inventory_rows()
    assert len(rows) == 1
    assert rows[0]["id"] == doc.id
    assert rows[0]["operation_id"] == op.id
    assert rows[0]["sha256"] == hashlib.sha256(PDF_BYTES).hexdigest()
    assert rows[0]["original_filename"] == "inventario.pdf"
