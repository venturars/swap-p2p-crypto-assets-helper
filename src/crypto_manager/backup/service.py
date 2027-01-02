"""Creación y restauración verificada y cifrada de copias ZIP de la BD y documentos."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from Crypto.Cipher import AES
from sqlalchemy.orm import Session

from crypto_manager.config.settings import Settings
from crypto_manager.database.session import get_engine, reset_engine
from crypto_manager.models.types import iso_utc, utcnow
from crypto_manager.operations.errors import DomainError

DB_ARCNAME = "app.db"
DOCS_ARCNAME = "private_documents"
MANIFEST_ARCNAME = "manifest.json"
HEADER_ARCNAME = "backup.header.json"
PAYLOAD_ARCNAME = "backup.enc"
CIPHER = "AES-256-GCM"
KDF = "scrypt"
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_BYTES = 32


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sqlite_target(database_url: str) -> Path:
    raw = database_url.split("://", 1)[1].split("?", 1)[0].split("#", 1)[0]
    if raw.startswith("//"):
        path = Path(raw[1:])
    elif raw == "/:memory:":
        path = Path(":memory:")
    else:
        path = Path(raw.lstrip("/"))
    if str(path) == ":memory:":
        raise ValueError("No se puede respaldar una base de datos en memoria")
    return path


def _safe_member(name: str) -> Path:
    candidate = Path(name)
    if candidate.is_absolute() or ".." in candidate.parts or "\x00" in name:
        raise ValueError(f"Ruta insegura en el archivo: {name}")
    return candidate


def _require_key(settings: Settings) -> str:
    key = settings.backup_encryption_key.strip()
    if not key:
        raise DomainError(
            "Configure BACKUP_ENCRYPTION_KEY en .env para crear o restaurar copias",
            code="CLAVE_RESPALDO_REQUERIDA",
        )
    return key


def _derive_key(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=_KEY_BYTES
    )


def _encrypt_payload(plain: bytes, password: str) -> tuple[bytes, dict[str, Any]]:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(12)
    cipher = AES.new(_derive_key(password, salt), AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(plain)
    header = {
        "version": 2,
        "cipher": CIPHER,
        "kdf": KDF,
        "salt": salt.hex(),
        "nonce": nonce.hex(),
        "payload_sha256": _sha256_bytes(tag + ciphertext),
    }
    return tag + ciphertext, header


def _decrypt_payload(payload: bytes, header: dict[str, Any], password: str) -> bytes:
    if header.get("cipher") != CIPHER or header.get("kdf") != KDF:
        raise ValueError("Copia inválida: cifrado no soportado")
    if header.get("payload_sha256") != _sha256_bytes(payload):
        raise ValueError("Verificación fallida del contenido cifrado; datos sin modificar")
    try:
        salt = bytes.fromhex(str(header["salt"]))
        nonce = bytes.fromhex(str(header["nonce"]))
        tag, ciphertext = payload[:16], payload[16:]
        return AES.new(_derive_key(password, salt), AES.MODE_GCM, nonce=nonce).decrypt_and_verify(
            ciphertext, tag
        )
    except (KeyError, ValueError):
        raise ValueError("No se pudo descifrar la copia; compruebe BACKUP_ENCRYPTION_KEY") from None


def read_plain_backup(archive_path: Path | str, key: str) -> bytes:
    """Devuelve el ZIP interior descifrado; útil para inspeccionar o preparar copias de prueba."""
    with zipfile.ZipFile(archive_path, "r") as outer:
        if HEADER_ARCNAME not in outer.namelist():
            raise ValueError("Copia sin cifrar: no se puede abrir con clave")
        header = json.loads(outer.read(HEADER_ARCNAME).decode("utf-8"))
        return _decrypt_payload(outer.read(PAYLOAD_ARCNAME), header, key)


def _open_inner_zip(archive_path: Path, settings: Settings, *, allow_plain: bool) -> bytes:
    """Abre el ZIP interior cifrado, o el ZIP directo si se permite explícitamente una copia antigua."""
    with zipfile.ZipFile(archive_path, "r") as outer:
        if HEADER_ARCNAME in outer.namelist():
            header = json.loads(outer.read(HEADER_ARCNAME).decode("utf-8"))
            return _decrypt_payload(outer.read(PAYLOAD_ARCNAME), header, _require_key(settings))
    if allow_plain:
        return archive_path.read_bytes()
    raise ValueError(
        "Copia sin cifrar: para restaurar copias anteriores pase allow_plain=True "
        "y compruebe el origen del archivo"
    )


class BackupService:
    """Empaqueta y cifra la base de datos activa mediante sqlite3.Connection.backup()."""

    def __init__(self, settings: Settings, session: Session) -> None:
        self.settings = settings
        self.session = session

    def create_backup(self, label: str | None = None) -> Path:
        """Crea un ZIP cifrado con app.db, private_documents/ y manifest.json verificado.

        Si la sesión tiene cambios pendientes, los confirma antes de copiar para que la
        instantánea sea coherente y no bloquee el backup de SQLite.
        """
        key = _require_key(self.settings)
        self.settings.ensure_directories()
        db_path = _sqlite_target(self.settings.database_url)
        if not db_path.is_file():
            raise FileNotFoundError(f"No existe la base de datos: {db_path}")
        if self.session.in_transaction():
            self.session.commit()

        with tempfile.TemporaryDirectory(prefix="crypto-backup-") as tmp:
            staging = Path(tmp)
            db_copy = staging / DB_ARCNAME
            source = sqlite3.connect(db_path)
            try:
                dest = sqlite3.connect(db_copy)
                try:
                    source.backup(dest)
                finally:
                    dest.close()
            finally:
                source.close()

            docs_root = self.settings.documents_dir.resolve()
            files: dict[str, str] = {DB_ARCNAME: _sha256(db_copy)}
            if docs_root.is_dir():
                for item in sorted(docs_root.rglob("*")):
                    if item.is_file():
                        rel = f"{DOCS_ARCNAME}/{item.relative_to(docs_root).as_posix()}"
                        copied = staging / rel
                        copied.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, copied)
                        files[rel] = _sha256(copied)

            manifest: dict[str, Any] = {
                "version": 1,
                "created_at": iso_utc(utcnow()),
                "label": label,
                "files": files,
            }
            (staging / MANIFEST_ARCNAME).write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )

            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as inner:
                for item in sorted(staging.rglob("*")):
                    if item.is_file():
                        inner.write(item, item.relative_to(staging).as_posix())
            payload, header = _encrypt_payload(buffer.getvalue(), key)

            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            safe_label = re.sub(r"[^A-Za-z0-9_-]+", "_", label or "").strip("_")
            name = f"backup_{stamp}_{safe_label}.zip" if safe_label else f"backup_{stamp}.zip"
            final_path = self.settings.backup_dir / name
            temp_zip = final_path.with_suffix(".zip.tmp")
            with zipfile.ZipFile(temp_zip, "w", compression=zipfile.ZIP_STORED) as outer:
                outer.writestr(HEADER_ARCNAME, json.dumps(header, sort_keys=True))
                outer.writestr(PAYLOAD_ARCNAME, payload)
            os.replace(temp_zip, final_path)
            try:
                final_path.chmod(0o600)
            except OSError:
                pass
            return final_path

    def restore_backup(
        self, archive_path: Path | str, *, confirm: bool = False, allow_plain: bool = False
    ) -> None:
        """Verifica cifrado, manifiesto, hashes, integridad SQLite y auditoría antes de reemplazar."""
        if not confirm:
            raise ValueError("Se requiere confirm=True para restaurar una copia")
        archive_path = Path(archive_path)
        if not archive_path.is_file():
            raise FileNotFoundError(f"No existe el archivo: {archive_path}")

        plain_zip = _open_inner_zip(archive_path, self.settings, allow_plain=allow_plain)
        db_path = _sqlite_target(self.settings.database_url)
        docs_root = self.settings.documents_dir.resolve()

        with tempfile.TemporaryDirectory(prefix="crypto-restore-") as tmp:
            extracted = Path(tmp) / "content"
            extracted.mkdir()
            with zipfile.ZipFile(io.BytesIO(plain_zip), "r") as archive:
                for info in archive.infolist():
                    rel = _safe_member(info.filename)
                    target = extracted / rel
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.open(info, "r") as src, target.open("wb") as dst:
                        shutil.copyfileobj(src, dst)

            manifest_path = extracted / MANIFEST_ARCNAME
            if not manifest_path.is_file():
                raise ValueError("Copia inválida: falta manifest.json")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            files: dict[str, str] = manifest.get("files", {})
            if DB_ARCNAME not in files:
                raise ValueError("Copia inválida: falta app.db en el manifiesto")
            for rel, expected_hash in files.items():
                item = extracted / _safe_member(rel)
                if not item.is_file() or _sha256(item) != expected_hash:
                    raise ValueError(f"Verificación fallida para {rel}; datos sin modificar")
            db_copy = extracted / DB_ARCNAME
            with db_copy.open("rb") as handle:
                if handle.read(16) != b"SQLite format 3\x00":
                    raise ValueError("app.db no es una base de datos SQLite válida")
            conn = sqlite3.connect(db_copy)
            try:
                if conn.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                    raise ValueError("app.db falla PRAGMA integrity_check; datos sin modificar")
                if conn.execute("PRAGMA foreign_key_check").fetchall():
                    raise ValueError("app.db tiene claves foráneas rotas; datos sin modificar")
                columnas = {
                    row[1] for row in conn.execute("PRAGMA table_info(audit_log)").fetchall()
                }
                if (
                    not {"entity_type", "entity_id", "action", "before_json", "after_json"}
                    <= columnas
                ):
                    raise ValueError("app.db no tiene la tabla de auditoría esperada")
            finally:
                conn.close()

            # Todo verificado: sustituir BD y documentos con vuelta atrás si falla.
            get_engine().dispose()
            db_path.parent.mkdir(parents=True, exist_ok=True)
            staged_db = db_path.with_name(db_path.name + ".restore_tmp")
            shutil.copy2(db_copy, staged_db)
            os.replace(staged_db, db_path)
            for sidecar in (Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
                sidecar.unlink(missing_ok=True)

            staging_docs = Path(tmp) / "previous_documents"
            docs_replaced = False
            try:
                if docs_root.exists():
                    shutil.move(str(docs_root), str(staging_docs))
                docs_root.mkdir(parents=True, exist_ok=True)
                restored_docs = extracted / DOCS_ARCNAME
                if restored_docs.is_dir():
                    for item in restored_docs.rglob("*"):
                        rel = item.relative_to(restored_docs)
                        target = docs_root / rel
                        if item.is_dir():
                            target.mkdir(parents=True, exist_ok=True)
                        elif item.is_file():
                            target.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(item, target)
                docs_replaced = True
            finally:
                if not docs_replaced and staging_docs.exists():
                    shutil.move(str(staging_docs), str(docs_root))

        reset_engine()
        self.session.expire_all()

        # Los ficheros extraídos heredan el umask del proceso: al terminar se reponen los
        # permisos restrictivos sobre la base y los justificantes restaurados (RF-14).
        self.settings.ensure_directories()
        restaurados = [db_path] + [item for item in docs_root.rglob("*") if item.is_file()]
        for ruta in restaurados:
            try:
                ruta.chmod(0o600)
            except OSError:
                # En sistemas sin chmod POSIX se mantiene el permiso del sistema.
                pass
