"""Gestión segura de documentos adjuntos en disco privado."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.models import BankTransaction, Document
from crypto_manager.operations.errors import DomainError, NotFoundError
from crypto_manager.repositories.audit import record_audit
from crypto_manager.repositories.base import escape_like
from crypto_manager.repositories.retention import active_filter, is_blocked

_MAGIC: dict[str, bytes] = {
    ".pdf": b"%PDF-",
    ".jpg": b"\xff\xd8\xff",
    ".jpeg": b"\xff\xd8\xff",
    ".png": b"\x89PNG\r\n\x1a\n",
}

_MIME: dict[str, str] = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def _sanitize_filename(original_filename: str) -> str:
    if not original_filename or "\x00" in original_filename:
        raise DomainError("Nombre de fichero inválido")
    if "/" in original_filename or "\\" in original_filename or ".." in original_filename:
        raise DomainError("El nombre de fichero no puede contener rutas ni '..'")
    clean = Path(original_filename).name.strip()
    if not clean or clean in {".", ".."}:
        raise DomainError("Nombre de fichero inválido")
    return clean


def _snapshot(doc: Document) -> dict[str, Any]:
    return {
        attr.key: getattr(doc, attr.key)
        for attr in doc.__mapper__.column_attrs  # type: ignore[attr-defined]
    }


class DocumentService:
    """Guarda ficheros con nombre aleatorio, comprueba magic bytes y audita cambios."""

    def __init__(self, settings: Settings, session: Session) -> None:
        self.settings = settings
        self.session = session

    def _documents_root(self) -> Path:
        self.settings.ensure_directories()
        return self.settings.documents_dir.resolve()

    def _require_bank_transaction(self, bank_transaction_id: int) -> BankTransaction:
        tx = self.session.get(BankTransaction, bank_transaction_id)
        if tx is None:
            raise NotFoundError(f"Transacción bancaria {bank_transaction_id} no encontrada")
        return tx

    def upload(
        self,
        file_bytes: bytes,
        original_filename: str,
        operation_id: str | None = None,
        category: str | None = None,
        description: str | None = None,
        *,
        bank_transaction_id: int | None = None,
    ) -> Document:
        """Valida, escribe con 'xb' (sin sobrescribir) y registra el documento.

        Cuando se indica ``bank_transaction_id``, la transacción bancaria debe existir;
        la comprobación ocurre antes de escribir el fichero para no dejar huérfanos en disco.
        """
        if bank_transaction_id is not None:
            self._require_bank_transaction(bank_transaction_id)
        clean_name = _sanitize_filename(original_filename)
        ext = Path(clean_name).suffix.lower()
        allowed = self.settings.allowed_extensions()
        if ext not in allowed:
            raise DomainError(f"Extensión no permitida: {ext or '(sin extensión)'}")
        if not file_bytes:
            raise DomainError("El fichero está vacío")
        if len(file_bytes) > self.settings.max_document_size_bytes:
            raise DomainError("El fichero supera el tamaño máximo permitido")
        if ext in _MAGIC and not file_bytes.startswith(_MAGIC[ext]):
            raise DomainError(f"La cabecera del fichero no coincide con la extensión {ext}")

        root = self._documents_root()
        internal_filename = uuid4().hex + ext
        target = root / internal_filename
        with target.open("xb") as handle:
            handle.write(file_bytes)
        try:
            target.chmod(0o600)
        except OSError:
            pass

        doc = Document(
            id=str(uuid4()),
            operation_id=operation_id,
            bank_transaction_id=bank_transaction_id,
            original_filename=clean_name,
            internal_filename=internal_filename,
            file_type=ext.lstrip("."),
            mime_type=_MIME.get(ext) or mimetypes.guess_type(clean_name)[0],
            file_size=len(file_bytes),
            sha256=hashlib.sha256(file_bytes).hexdigest(),
            category=category,
            description=description,
            storage_path=internal_filename,
        )
        try:
            self.session.add(doc)
            self.session.flush()
            record_audit(
                self.session,
                "document",
                doc.id,
                "create",
                None,
                _snapshot(doc),
                reason="Carga de documento",
            )
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return doc

    def resolve_path(self, doc: Document) -> Path:
        """Resuelve la ruta y garantiza que permanece dentro de documents_dir."""
        root = self._documents_root()
        candidate = Path(doc.storage_path)
        if candidate.is_absolute():
            raise DomainError("Ruta de documento absoluta no permitida")
        resolved = (root / candidate).resolve()
        if not resolved.is_relative_to(root):
            raise DomainError("Ruta de documento fuera del directorio privado")
        return resolved

    def read_preview(self, doc: Document, max_bytes: int = 65536) -> str:
        """Vista previa textual para txt/csv sin cargar el fichero completo."""
        if doc.file_type.lower() not in {"txt", "csv"}:
            raise DomainError("La vista previa solo está disponible para txt y csv")
        path = self.resolve_path(doc)
        with path.open("rb") as handle:
            data = handle.read(max_bytes)
        return data.decode("utf-8", errors="replace")

    def read_bytes(self, doc: Document) -> bytes:
        """Lee el contenido completo para descarga o visualización."""
        return self.resolve_path(doc).read_bytes()

    def _get(self, doc_id: str) -> Document:
        doc = self.session.get(Document, doc_id)
        if doc is None or is_blocked(self.session, "documents", doc_id):
            raise NotFoundError(f"Documento {doc_id} no encontrado")
        return doc

    def get_document(self, doc_id: str) -> Document:
        """Obtiene un documento por ID sin exponer el modelo a la capa de UI."""
        return self._get(doc_id)

    def associate(self, doc_id: str, operation_id: str, reason: str = "") -> Document:
        doc = self._get(doc_id)
        before = _snapshot(doc)
        doc.operation_id = operation_id
        self.session.flush()
        record_audit(self.session, "document", doc.id, "associate", before, _snapshot(doc), reason)
        return doc

    def associate_bank_transaction(
        self, doc_id: str, bank_transaction_id: int, reason: str = ""
    ) -> Document:
        """Vincula un documento existente a una transacción bancaria y audita el cambio."""
        self._require_bank_transaction(bank_transaction_id)
        doc = self._get(doc_id)
        before = _snapshot(doc)
        doc.bank_transaction_id = bank_transaction_id
        self.session.flush()
        record_audit(
            self.session,
            "document",
            doc.id,
            "associate_bank_transaction",
            before,
            _snapshot(doc),
            reason,
        )
        return doc

    def unassociate_bank_transaction(self, doc_id: str, reason: str = "") -> Document:
        """Desvincula un documento de su transacción bancaria y audita el cambio."""
        doc = self._get(doc_id)
        before = _snapshot(doc)
        doc.bank_transaction_id = None
        self.session.flush()
        record_audit(
            self.session,
            "document",
            doc.id,
            "unassociate_bank_transaction",
            before,
            _snapshot(doc),
            reason,
        )
        return doc

    def unassociate(self, doc_id: str, reason: str = "") -> Document:
        doc = self._get(doc_id)
        before = _snapshot(doc)
        doc.operation_id = None
        self.session.flush()
        record_audit(
            self.session, "document", doc.id, "unassociate", before, _snapshot(doc), reason
        )
        return doc

    def update_description(
        self,
        doc_id: str,
        description: str | None = None,
        category: str | None = None,
        reason: str = "",
    ) -> Document:
        doc = self._get(doc_id)
        before = _snapshot(doc)
        doc.description = description
        doc.category = category
        self.session.flush()
        record_audit(self.session, "document", doc.id, "update", before, _snapshot(doc), reason)
        return doc

    def delete_document(self, doc_id: str, *, confirm_delete: bool = False) -> None:
        """Elimina fichero y registro de documento; exige confirmación explícita."""
        if not confirm_delete:
            raise DomainError("Se requiere confirm_delete=True para eliminar un documento")
        doc = self._get(doc_id)
        before = _snapshot(doc)
        path = self.resolve_path(doc)
        self.session.delete(doc)
        self.session.flush()
        record_audit(
            self.session, "document", str(doc_id), "delete", before, None, "Baja confirmada"
        )
        path.unlink(missing_ok=True)

    def list_documents(
        self,
        operation_id: str | None = None,
        query: str | None = None,
        *,
        bank_transaction_id: int | None = None,
    ) -> list[Document]:
        stmt = select(Document).where(
            active_filter(session=self.session, entity_type="documents", id_column=Document.id)
        )
        if operation_id:
            stmt = stmt.where(Document.operation_id == operation_id)
        if bank_transaction_id is not None:
            stmt = stmt.where(Document.bank_transaction_id == bank_transaction_id)
        if query:
            pattern = f"%{escape_like(query.strip())}%"
            stmt = stmt.where(
                or_(
                    Document.original_filename.ilike(pattern, escape="\\"),
                    Document.description.ilike(pattern, escape="\\"),
                    Document.category.ilike(pattern, escape="\\"),
                )
            )
        stmt = stmt.order_by(Document.uploaded_at.desc())
        return list(self.session.scalars(stmt).all())

    def inventory_rows(self) -> list[dict[str, Any]]:
        """Filas trazables con identificador, operación y hash de cada documento."""
        return [
            {
                "id": doc.id,
                "operation_id": doc.operation_id,
                "bank_transaction_id": doc.bank_transaction_id,
                "original_filename": doc.original_filename,
                "internal_filename": doc.internal_filename,
                "file_type": doc.file_type,
                "mime_type": doc.mime_type,
                "file_size": doc.file_size,
                "sha256": doc.sha256,
                "category": doc.category,
                "description": doc.description,
                "storage_path": doc.storage_path,
                "uploaded_at": doc.uploaded_at,
            }
            for doc in self.list_documents()
        ]
