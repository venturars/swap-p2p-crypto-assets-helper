"""Exportaciones CSV/XLSX sin pérdida Decimal y backups ZIP verificados."""

from __future__ import annotations

import csv
import io
import json
import os
import stat
import zipfile
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.backup.service import (
    DB_ARCNAME,
    DOCS_ARCNAME,
    HEADER_ARCNAME,
    MANIFEST_ARCNAME,
    PAYLOAD_ARCNAME,
    read_plain_backup,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import CashMovement, Document, Operation
from crypto_manager.operations.schemas import CashMovementCreate, OperationCreate
from crypto_manager.reports.exporter import (
    export_cash_movements,
    export_documents_inventory,
    export_operations,
)

PDF_BYTES = b"%PDF-1.4\ncontenido\n%%EOF\n"


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _read_xlsx(path: Path) -> list[dict[str, object]]:
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = book.active
        rows = list(sheet.iter_rows(values_only=True))
        headers = [str(cell) if cell is not None else "" for cell in rows[0]]
        return [
            {headers[i]: ("" if row[i] is None else row[i]) for i in range(len(headers))}
            for row in rows[1:]
        ]
    finally:
        book.close()


def _seed_data(
    services: SimpleNamespace, session: Session
) -> tuple[Operation, CashMovement, Document]:
    from datetime import datetime

    op = services.operations.create_operation(
        OperationCreate(
            operation_type="buy_crypto_eur",
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            eur_amount=Decimal("1234.56"),
            crypto_amount=Decimal("987654.123456"),
            exchange_rate=Decimal("0.9234000000"),
            description="Operación de exportación",
        )
    )
    mov = services.cash.add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            amount_eur=Decimal("1500.50"),
            direction="incoming",
            operation_id=op.id,
            description="Entrada de efectivo",
        )
    )
    doc = services.documents.upload(
        PDF_BYTES, "justificante.pdf", operation_id=op.id, category="recibo"
    )
    session.commit()
    return op, mov, doc


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_operations_conserva_decimal_e_ids(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    op, _, _ = _seed_data(services, session)
    path = tmp_path / f"operaciones.{fmt}"
    assert export_operations(session, path, fmt) == path
    assert path.is_file()
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == op.id
    assert row["eur_amount"] == "1234.56"
    assert row["crypto_amount"] == "987654.123456"
    assert row["exchange_rate"] == "0.9234000000"
    assert "e" not in str(row["crypto_amount"]).lower()
    assert "tax_classification" in row
    assert "counterparty_id" not in row


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_operaciones_sin_contraparte_id(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    # RNF-12: la cabecera y las filas de operaciones no traen counterparty_id.
    _seed_data(services, session)
    path = tmp_path / f"operaciones-sin-contraparte.{fmt}"
    export_operations(session, path, fmt)
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    assert all("counterparty" not in str(key) for key in rows[0])
    if fmt == "csv":
        assert b"counterparty_id" not in path.read_bytes()


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_cash_movements_conserva_decimal_y_trazabilidad(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    op, mov, doc = _seed_data(services, session)
    path = tmp_path / f"efectivo.{fmt}"
    assert export_cash_movements(session, path, fmt) == path
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    row = rows[0]
    assert str(row["id"]) == str(mov.id)
    assert row["amount_eur"] == "1500.50"
    assert row["operation_id"] == op.id
    assert "document_id" in row
    assert doc.id is not None


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_efectivo_sin_recibo_ni_notas(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    # RF-10 y RNF-14: la exportación de efectivo no trae recibo ni notas.
    _seed_data(services, session)
    path = tmp_path / f"efectivo-sin-recibo.{fmt}"
    export_cash_movements(session, path, fmt)
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    assert "receipt_number" not in rows[0]
    assert "notes" not in rows[0]
    if fmt == "csv":
        assert b"receipt_number" not in path.read_bytes()


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_efectivo_sin_referencia_de_contraparte(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    # RNF-12: la referencia de contraparte no sale ni como columna ni como valor.
    services.cash.add_movement(
        CashMovementCreate(
            occurred_at=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            amount_eur=Decimal("20.00"),
            direction="outgoing",
            counterparty_reference="Ref-contraparte-55",
        )
    )
    session.commit()
    path = tmp_path / f"efectivo-sin-ref.{fmt}"
    export_cash_movements(session, path, fmt)
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    assert "counterparty_reference" not in rows[0]
    assert "Ref-contraparte-55" not in str(rows[0].values())
    assert rows[0]["amount_eur"] == "20.00"
    if fmt == "csv":
        assert b"Ref-contraparte-55" not in path.read_bytes()


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_export_documents_inventory_incluye_hash_y_operacion(
    services: SimpleNamespace, session: Session, tmp_path: Path, fmt: str
) -> None:
    op, _, doc = _seed_data(services, session)
    path = tmp_path / f"inventario.{fmt}"
    assert export_documents_inventory(session, path, fmt) == path
    rows = _read_csv(path) if fmt == "csv" else _read_xlsx(path)
    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == doc.id
    assert row["operation_id"] == op.id
    assert row["sha256"] == doc.sha256
    assert row["original_filename"] == "justificante.pdf"


def test_create_backup_genera_zip_con_bd_documentos_y_manifiesto(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    op, _, doc = _seed_data(services, session)
    archive = services.backup.create_backup(label="prueba")
    assert archive.is_file()
    assert archive.parent == settings.backup_dir
    with zipfile.ZipFile(archive) as outer:
        assert set(outer.namelist()) == {HEADER_ARCNAME, PAYLOAD_ARCNAME}
    inner = read_plain_backup(archive, settings.backup_encryption_key)
    with zipfile.ZipFile(io.BytesIO(inner)) as zf:
        names = set(zf.namelist())
        assert DB_ARCNAME in names
        assert MANIFEST_ARCNAME in names
        assert f"{DOCS_ARCNAME}/{doc.internal_filename}" in names
        manifest = json.loads(zf.read(MANIFEST_ARCNAME).decode("utf-8"))
        assert manifest["version"] == 1
        assert manifest["label"] == "prueba"
        assert DB_ARCNAME in manifest["files"]
        assert f"{DOCS_ARCNAME}/{doc.internal_filename}" in manifest["files"]
        for member, expected_hash in manifest["files"].items():
            import hashlib

            assert hashlib.sha256(zf.read(member)).hexdigest() == expected_hash
    assert session.get(Operation, op.id) is not None


def test_restore_sin_confirm_falla_y_no_modifica_datos(
    services: SimpleNamespace, session: Session
) -> None:
    op, _, doc = _seed_data(services, session)
    archive = services.backup.create_backup()
    session.execute(
        Operation.__table__.update().where(Operation.id == op.id).values(description="OTRA")
    )
    session.commit()
    with pytest.raises(ValueError, match="confirm=True"):
        services.backup.restore_backup(archive)
    session.expire_all()
    assert session.get(Operation, op.id).description == "OTRA"
    assert session.get(Document, doc.id) is not None


def test_restore_con_confirm_recupera_bd_y_documentos(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    op, mov, doc = _seed_data(services, session)
    mov_id = mov.id
    doc_id = doc.id
    archive = services.backup.create_backup()
    doc_path = settings.documents_dir / doc.internal_filename
    assert doc_path.read_bytes() == PDF_BYTES

    session.execute(
        Operation.__table__.update().where(Operation.id == op.id).values(description="ALTERADA")
    )
    session.execute(CashMovement.__table__.delete().where(CashMovement.id == mov_id))
    session.commit()
    doc_path.write_bytes(b"%PDF-1.4\nmanipulado\n%%EOF\n")
    session.expire_all()
    assert session.get(Operation, op.id).description == "ALTERADA"
    assert session.get(CashMovement, mov_id) is None
    # La sesión de pruebas libera su conexión antes de que restore sustituya el fichero.
    session.close()

    services.backup.restore_backup(archive, confirm=True)
    session.expire_all()
    restored_op = session.get(Operation, op.id)
    assert restored_op is not None
    assert restored_op.description == "Operación de exportación"
    assert restored_op.eur_amount == Decimal("1234.56")
    assert session.get(CashMovement, mov_id) is not None
    assert session.get(Document, doc_id) is not None
    assert doc_path.read_bytes() == PDF_BYTES
    assert len(session.scalars(select(Operation)).all()) == 1


def test_restore_reaplica_permisos_restrictivos(
    services: SimpleNamespace, settings: Settings, session: Session
) -> None:
    """RF-14 y escenario 14: extraído con umask generoso, la restauración repone 0600 y 0700."""
    op, _, doc = _seed_data(services, session)
    archive = services.backup.create_backup()
    session.close()

    antiguo_umask = os.umask(0o000)
    try:
        services.backup.restore_backup(archive, confirm=True)
    finally:
        os.umask(antiguo_umask)

    db_path = settings.sqlite_path()
    assert db_path is not None
    assert stat.S_IMODE(db_path.stat().st_mode) == 0o600
    doc_path = settings.documents_dir / doc.internal_filename
    assert stat.S_IMODE(doc_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(settings.documents_dir.stat().st_mode) == 0o700
    assert stat.S_IMODE(settings.backup_dir.stat().st_mode) == 0o700
    session.expire_all()
    assert session.get(Operation, op.id) is not None
    assert doc_path.read_bytes() == PDF_BYTES


def test_restore_tolera_sistemas_sin_chmod(
    services: SimpleNamespace,
    settings: Settings,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CB-03: sin chmod POSIX la restauración continúa y mantiene el permiso del sistema."""
    op, _, doc = _seed_data(services, session)
    archive = services.backup.create_backup()
    session.close()

    def _sin_chmod(self: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        raise OSError("chmod no soportado")

    monkeypatch.setattr(Path, "chmod", _sin_chmod)
    services.backup.restore_backup(archive, confirm=True)

    session.expire_all()
    assert session.get(Operation, op.id) is not None
    assert (settings.documents_dir / doc.internal_filename).is_file()


def test_restore_rechaza_zip_manipulado_sin_destruir_datos(
    services: SimpleNamespace, settings: Settings, session: Session, tmp_path: Path
) -> None:
    op, _, doc = _seed_data(services, session)
    archive = services.backup.create_backup()
    tampered = tmp_path / "manipulado.zip"
    member = f"{DOCS_ARCNAME}/{doc.internal_filename}"
    inner = read_plain_backup(archive, settings.backup_encryption_key)
    buffer = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(inner)) as src, zipfile.ZipFile(buffer, "w") as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == member:
                data = b"%PDF-1.4\ncambiado\n%%EOF\n"
            dst.writestr(info.filename, data)
    tampered.write_bytes(buffer.getvalue())

    with pytest.raises(ValueError, match="Verificación fallida"):
        services.backup.restore_backup(tampered, confirm=True, allow_plain=True)
    session.expire_all()
    assert session.get(Operation, op.id) is not None
    assert session.get(Document, doc.id) is not None
    assert (settings.documents_dir / doc.internal_filename).read_bytes() == PDF_BYTES


def test_copia_sin_clave_falla_y_copia_antigua_sin_cifrar_exige_permiso(
    services: SimpleNamespace, settings: Settings, session: Session, tmp_path: Path
) -> None:
    """Sin BACKUP_ENCRYPTION_KEY no se crea copia; una copia antigua sin cifrar no se restaura a ciegas."""
    from crypto_manager.operations.errors import DomainError

    _seed_data(services, session)
    sin_clave = settings.model_copy(update={"backup_encryption_key": ""})
    with pytest.raises(DomainError, match="BACKUP_ENCRYPTION_KEY"):
        services.backup.__class__(sin_clave, session).create_backup()

    archive = services.backup.create_backup()
    plain = tmp_path / "antigua-sin-cifrar.zip"
    plain.write_bytes(read_plain_backup(archive, settings.backup_encryption_key))
    with pytest.raises(ValueError, match="Copia sin cifrar"):
        services.backup.restore_backup(plain, confirm=True)


def test_exportaciones_no_incluyen_contrapartes_onchain(
    services: SimpleNamespace, session: Session, tmp_path: Path
) -> None:
    """RNF-08: direcciones de contraparte y raw_payload on-chain quedan fuera de CSV y XLSX."""
    from datetime import datetime

    from crypto_manager.models import Asset, BlockchainTransaction, Token, Wallet

    _seed_data(services, session)
    counterparty = "0x9999999999999999999999999999999999999999"
    asset = Asset(code="USDC_BASE", name="USDC Base", asset_type="crypto", decimals=6)
    token = Token(
        chain_id=8453,
        contract_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        original_address="0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913",
        symbol="USDC",
        decimals=6,
        is_native_issuance=True,
    )
    wallet = Wallet(
        alias="Cartera",
        address="0x1111111111111111111111111111111111111111",
        display_address="0x1111...1111",
        is_active=True,
    )
    session.add_all([asset, token, wallet])
    session.flush()
    token.asset_id = asset.id
    session.add(
        BlockchainTransaction(
            chain_id=8453,
            tx_hash="0x" + "c" * 64,
            log_index=0,
            block_number=42,
            block_timestamp=datetime(2026, 6, 10, 9, 0, tzinfo=UTC),
            token_id=token.id,
            asset_id=asset.id,
            wallet_id=wallet.id,
            direction="incoming",
            from_address=counterparty,
            to_address=wallet.address,
            amount=Decimal("1.5"),
            raw_payload={"address": counterparty, "data": "0x16e360"},
        )
    )
    session.commit()

    exporters = [export_operations, export_cash_movements, export_documents_inventory]
    for fmt in ("csv", "xlsx"):
        for index, exporter in enumerate(exporters):
            path = tmp_path / f"salida-{index}.{fmt}"
            exporter(session, path, fmt)
            if fmt == "csv":
                content = path.read_text(encoding="utf-8-sig")
            else:
                book = load_workbook(path, read_only=True, data_only=True)
                try:
                    content = " ".join(
                        str(cell)
                        for row in book.active.iter_rows(values_only=True)
                        for cell in row
                        if cell is not None
                    )
                finally:
                    book.close()
            assert counterparty not in content
            assert "raw_payload" not in content
            assert "0x16e360" not in content
