"""Cobertura de ramas de error, reintentos y validación en Enable Banking y backups."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests
from Crypto.PublicKey import RSA
from sqlalchemy import select
from sqlalchemy.orm import Session

from crypto_manager.backup import service as backup_service
from crypto_manager.backup.service import DB_ARCNAME, MANIFEST_ARCNAME, BackupService
from crypto_manager.banking import enable_banking as eb
from crypto_manager.banking.enable_banking import (
    EnableBankingError,
    EnableBankingProvider,
    build_jwt,
)
from crypto_manager.config.settings import Settings
from crypto_manager.models import Asset, BankAccount, BankTransaction, SyncHistory


class _Response:
    """Respuesta HTTP simulada, sin red y con control sobre JSON inválido."""

    def __init__(
        self,
        status: int = 200,
        payload: Any = None,
        *,
        text: str | None = None,
        json_error: Exception | None = None,
    ) -> None:
        self.status_code = status
        self.ok = 200 <= status < 300
        self._payload = {} if payload is None else payload
        self.text = json.dumps(self._payload) if text is None else text
        self._json_error = json_error

    def json(self) -> Any:
        if self._json_error is not None:
            raise self._json_error
        return json.loads(self.text)


class _HttpClient:
    """Cliente HTTP simulado que devuelve respuestas o excepciones en orden."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
        timeout: int = 30,
    ) -> _Response:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "json": json,
                "params": params,
                "timeout": timeout,
            }
        )
        if not self.responses:
            return _Response()
        item = self.responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


@pytest.fixture(scope="module")
def rsa_pem() -> bytes:
    """Clave RSA efímera generada en memoria; no es ninguna clave real."""
    return RSA.generate(2048).export_key("PEM")


@pytest.fixture()
def eb_config(tmp_path: Path, settings: Settings, rsa_pem: bytes) -> Settings:
    """Ajustes de Enable Banking con clave temporal en disco."""
    key_path = tmp_path / "enable-banking-test.pem"
    key_path.write_bytes(rsa_pem)
    key_path.chmod(0o600)
    return settings.model_copy(
        update={
            "enable_banking_app_id": "app-cobertura",
            "enable_banking_private_key_path": key_path,
        }
    )


def _provider(
    cfg: Settings,
    http: _HttpClient,
    session: Session | None = None,
    *,
    session_id: str | None = None,
) -> EnableBankingProvider:
    provider = EnableBankingProvider(cfg, session, http=http)  # type: ignore[arg-type]
    provider._session_id = session_id
    return provider


def _transaction_row(uid: str = "acc-falta-id") -> dict[str, Any]:
    """Fila de movimiento ya normalizada para inyectar en sync_transactions."""
    return {
        "account_uid": uid,
        "entry_reference": "ref-cobertura",
        "booking_date": "2026-06-10",
        "value_date": None,
        "amount_eur": Decimal("42.50"),
        "currency": "EUR",
        "direction": "incoming",
        "status": "completed",
        "description": "Abono de prueba",
        "counterparty_name": "Ana",
        "raw_payload": {
            "entry_reference": "ref-cobertura",
            "booking_date": "2026-06-10",
            "transaction_amount": {"currency": "EUR", "amount": "42.50"},
        },
    }


# --- Enable Banking: JWT, importes, checkpoint y configuración ---


def test_build_jwt_sin_app_id_o_clave_falla() -> None:
    with pytest.raises(EnableBankingError, match="Falta la configuración"):
        build_jwt("", b"clave-temporal")
    with pytest.raises(EnableBankingError, match="Falta la configuración"):
        build_jwt("app-cobertura", b"")


def test_decimal_amount_sin_importe_devuelve_cero() -> None:
    assert eb._decimal_amount(None) == Decimal("0.00")
    assert eb._decimal_amount({"amount": None}) == Decimal("0.00")


def test_checkpoint_se_carga_desde_historial_y_guarda_sesion(
    eb_config: Settings, session: Session
) -> None:
    session.add(
        SyncHistory(
            source_type="bank",
            provider="enable_banking",
            target=eb_config.enable_banking_aspsp_name,
            status="success",
            checkpoint={"session_id": "sess-checkpoint"},
        )
    )
    session.flush()

    http = _HttpClient([_Response(payload={"name": "app"}), _Response(payload={})])
    provider = EnableBankingProvider(eb_config, session, http=http)  # type: ignore[arg-type]
    assert provider._session_id == "sess-checkpoint"

    provider.connect()
    assert [call["url"].rsplit("/", 1)[-1] for call in http.calls] == [
        "application",
        "sess-checkpoint",
    ]

    provider._save_checkpoint()
    last = session.scalars(
        select(SyncHistory)
        .where(SyncHistory.provider == "enable_banking")
        .order_by(SyncHistory.id.desc())
    ).first()
    assert last is not None and last.checkpoint is not None
    assert last.checkpoint["session_id"] == "sess-checkpoint"


def test_checkpoint_y_sesion_sin_base_de_datos_son_no_op(
    eb_config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[int] = []
    monkeypatch.setattr(eb.time, "sleep", sleeps.append)
    http = _HttpClient([_Response(payload={"name": "app"})])
    provider = _provider(eb_config, http, session_id="sess-sin-bd")

    provider.connect()
    provider._save_checkpoint()
    assert provider._session_id == "sess-sin-bd"
    assert sleeps == []


def test_private_key_sin_configuracion_falla(eb_config: Settings) -> None:
    sin_clave = eb_config.model_copy(
        update={"enable_banking_app_id": "", "enable_banking_private_key_path": None}
    )
    provider = _provider(sin_clave, _HttpClient([]))
    assert provider.configured is False
    with pytest.raises(EnableBankingError, match="ENABLEBANKING_APP_ID"):
        provider.connect()


# --- Enable Banking: reintentos, errores HTTP y sesión ---


def test_request_reintenta_errores_de_red_y_agota_intentos(
    eb_config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[int] = []
    monkeypatch.setattr(eb.time, "sleep", sleeps.append)
    fallos: list[Any] = [requests.ConnectionError("sin red") for _ in range(5)]
    provider = _provider(eb_config, _HttpClient(fallos))

    with pytest.raises(EnableBankingError, match="Error de red") as exc_info:
        provider.connect()
    assert isinstance(exc_info.value.__cause__, requests.ConnectionError)
    assert sleeps == [1, 2, 4, 8]


def test_request_reintenta_estados_transitorios_y_devuelve_json(
    eb_config: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: list[int] = []
    monkeypatch.setattr(eb.time, "sleep", sleeps.append)
    http = _HttpClient(
        [
            _Response(429, {"message": "límite"}),
            _Response(503, {"message": "no disponible"}),
            _Response(200, {"name": "app"}),
        ]
    )
    provider = _provider(eb_config, http)

    assert provider._request("GET", "/application") == {"name": "app"}
    assert sleeps == [1, 2]
    assert len(http.calls) == 3


def test_request_raise_en_http_no_ok_y_en_json_invalido(eb_config: Settings) -> None:
    provider = _provider(
        eb_config,
        _HttpClient([_Response(403, text="secreto-de-la-respuesta"), _Response(200, text="{mal")]),
    )
    with pytest.raises(EnableBankingError, match=r"HTTP 403"):
        provider._request("GET", "/application")
    with pytest.raises(EnableBankingError, match="Respuesta JSON inválida"):
        provider._request("GET", "/application")


def test_complete_authorization_sin_session_id_falla(eb_config: Settings) -> None:
    provider = _provider(eb_config, _HttpClient([_Response(200, {"accounts": []})]))
    with pytest.raises(EnableBankingError, match="no devolvió session_id"):
        provider.complete_authorization("codigo-simulado")


def test_require_session_sin_sesion_falla(eb_config: Settings) -> None:
    provider = _provider(eb_config, _HttpClient([]))
    with pytest.raises(EnableBankingError, match="Sin sesión AIS"):
        provider._require_session()


# --- Enable Banking: cuentas, parámetros y sincronización ---


def test_get_accounts_resuelve_detalles_y_omite_entradas_sin_uid(eb_config: Settings) -> None:
    http = _HttpClient(
        [
            _Response(200, {"accounts": ["acc-1", "acc-2"]}),
            _Response(
                200,
                {
                    "uid": "acc-1",
                    "name": "Revolut EUR",
                    "identification_hash": "hash-acc-1",
                    "account_id": {"iban": "ES9121000418450200051332"},
                },
            ),
            _Response(200, {"name": "Cuenta sin identificador"}),
        ]
    )
    provider = _provider(eb_config, http, session_id="sess-1")

    accounts = provider.get_accounts()
    assert len(accounts) == 1
    assert accounts[0]["uid"] == "acc-1"
    assert accounts[0]["iban_last4"] == "1332"
    assert [call["url"].split("api.enablebanking.com", 1)[-1] for call in http.calls] == [
        "/sessions/sess-1",
        "/accounts/acc-1/details",
        "/accounts/acc-2/details",
    ]


def test_get_transactions_incluye_strategy_en_parametros(eb_config: Settings) -> None:
    http = _HttpClient([_Response(200, {"transactions": []})])
    provider = _provider(eb_config, http, session_id="sess-1")

    assert (
        provider.get_transactions(
            date(2026, 6, 1), date(2026, 6, 30), account_uid="acc-1", strategy="latest"
        )
        == []
    )
    assert http.calls[0]["params"] == {
        "date_from": "2026-06-01",
        "date_to": "2026-06-30",
        "strategy": "latest",
    }


def test_sync_transactions_sin_sesion_de_bd_falla(eb_config: Settings) -> None:
    provider = _provider(eb_config, _HttpClient([]))
    with pytest.raises(EnableBankingError, match="sesión de base de datos"):
        provider.sync_transactions()


def test_sync_transactions_usa_cuenta_registrada_cuando_falta_id(
    eb_config: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = BankAccount(
        provider="enable_banking",
        external_account_id="hash-respaldo",
        name="Revolut EUR",
        currency="EUR",
    )
    session.add(account)
    session.flush()

    provider = _provider(eb_config, _HttpClient([]), session=session, session_id="sess-1")
    monkeypatch.setattr(provider, "get_transactions", lambda *a, **kw: [_transaction_row()])
    monkeypatch.setattr(provider, "get_accounts", lambda: [{"uid": "acc-falta-id"}])

    result = provider.sync_transactions()
    assert result == {"inserted": 1, "duplicates": 0, "total": 1}
    tx = session.scalars(select(BankTransaction)).one()
    assert tx.account_id == account.id
    assert tx.amount_eur == Decimal("42.50")
    assert tx.value_date is None


def test_sync_transactions_sin_cuenta_registrada_falla(
    eb_config: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = _provider(eb_config, _HttpClient([]), session=session, session_id="sess-1")
    monkeypatch.setattr(provider, "get_transactions", lambda *a, **kw: [_transaction_row()])
    monkeypatch.setattr(provider, "get_accounts", lambda: [{"uid": "acc-falta-id"}])

    with pytest.raises(EnableBankingError, match="No hay cuenta bancaria registrada"):
        provider.sync_transactions()


# --- Backup: rutas, validación de miembros y creación ---


@pytest.mark.parametrize(
    ("url", "esperado"),
    [
        ("sqlite:////tmp/demo/app.db", Path("/tmp/demo/app.db")),
        ("sqlite:///./data/app.db", Path("data/app.db")),
    ],
)
def test_sqlite_target_resuelve_rutas_absolutas_y_relativas(url: str, esperado: Path) -> None:
    assert backup_service._sqlite_target(url) == esperado


def test_sqlite_target_rechaza_base_en_memoria() -> None:
    # La rama "/:memory:" asigna Path(":memory:") y el guard posterior la rechaza.
    with pytest.raises(ValueError, match="en memoria"):
        backup_service._sqlite_target("sqlite:///:memory:")


@pytest.mark.parametrize("nombre", ["../secreto.txt", "/etc/passwd", "a\x00b"])
def test_safe_member_rechaza_rutas_inseguras(nombre: str) -> None:
    with pytest.raises(ValueError, match="Ruta insegura"):
        backup_service._safe_member(nombre)


def test_safe_member_acepta_ruta_relativa() -> None:
    assert backup_service._safe_member(f"{backup_service.DOCS_ARCNAME}/recibo.pdf") == Path(
        f"{backup_service.DOCS_ARCNAME}/recibo.pdf"
    )


def test_create_backup_sin_fichero_de_base_falla(settings: Settings) -> None:
    service = BackupService(settings, None)  # type: ignore[arg-type]
    with pytest.raises(FileNotFoundError, match="No existe la base de datos"):
        service.create_backup()


def test_create_backup_confirma_transaccion_y_tolera_fallo_de_chmod(
    settings: Settings,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session.add(Asset(code="EUR", name="Euro", asset_type="fiat"))
    session.flush()
    commits: list[int] = []
    real_commit = session.commit

    def contar_commit() -> None:
        commits.append(1)
        real_commit()

    monkeypatch.setattr(session, "commit", contar_commit)

    real_chmod = Path.chmod

    def chmod_sin_permiso_en_zip(path: Path, mode: int, *, follow_symlinks: bool = True) -> None:
        if path.suffix == ".zip":
            raise OSError("chmod no soportado")
        real_chmod(path, mode, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "chmod", chmod_sin_permiso_en_zip)

    archive = BackupService(settings, session).create_backup(label="cobertura")
    assert archive.is_file()
    assert commits == [1]
    assert re.search(r"backup_\d{8}T\d{6}Z_cobertura\.zip$", archive.name)


# --- Backup: restauración y validaciones ---


def _zip_contenido(rutas: dict[str, bytes]) -> bytes:
    """Construye un ZIP en memoria a partir de rutas y contenidos."""
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for nombre, datos in rutas.items():
            archive.writestr(nombre, datos)
    return buffer.getvalue()


def test_restore_sin_archivo_falla(settings: Settings, session: Session) -> None:
    service = BackupService(settings, session)
    with pytest.raises(FileNotFoundError, match="No existe el archivo"):
        service.restore_backup(settings.backup_dir / "inexistente.zip", confirm=True)


def test_restore_rechaza_zip_sin_manifiesto(
    settings: Settings, session: Session, tmp_path: Path
) -> None:
    archive = tmp_path / "sin-manifiesto.zip"
    archive.write_bytes(_zip_contenido({DB_ARCNAME: b"SQLite format 3\x00" + b"\x00" * 48}))
    with pytest.raises(ValueError, match="falta manifest.json"):
        BackupService(settings, session).restore_backup(archive, confirm=True)


def test_restore_rechaza_manifiesto_sin_app_db(
    settings: Settings, session: Session, tmp_path: Path
) -> None:
    contenido = b"documento sin base"
    manifest = {
        "version": 1,
        "files": {f"{backup_service.DOCS_ARCNAME}/a.txt": hashlib.sha256(contenido).hexdigest()},
    }
    archive = tmp_path / "sin-db.zip"
    archive.write_bytes(
        _zip_contenido(
            {
                f"{backup_service.DOCS_ARCNAME}/a.txt": contenido,
                MANIFEST_ARCNAME: json.dumps(manifest),
            }
        )
    )
    with pytest.raises(ValueError, match="falta app.db"):
        BackupService(settings, session).restore_backup(archive, confirm=True)


def test_restore_rechaza_app_db_que_no_es_sqlite(
    settings: Settings, session: Session, tmp_path: Path
) -> None:
    contenido = b"contenido que no encabeza SQLite"
    manifest = {"version": 1, "files": {DB_ARCNAME: hashlib.sha256(contenido).hexdigest()}}
    archive = tmp_path / "db-invalida.zip"
    archive.write_bytes(
        _zip_contenido({DB_ARCNAME: contenido, MANIFEST_ARCNAME: json.dumps(manifest)})
    )
    with pytest.raises(ValueError, match="no es una base de datos SQLite válida"):
        BackupService(settings, session).restore_backup(archive, confirm=True)


def test_restore_crea_directorios_del_zip_y_recupera_documentos_anidados(
    services: Any, settings: Settings, session: Session, tmp_path: Path
) -> None:
    session.add(Asset(code="EUR", name="Euro", asset_type="fiat"))
    session.commit()
    doc = settings.documents_dir / "nota.txt"
    doc.write_bytes(b"contenido original")

    original = services.backup.create_backup()
    anidado = "private_documents/sub/otra.txt"
    payload = b"documento anidado"
    con_directorios = tmp_path / "con-directorios.zip"
    with zipfile.ZipFile(original) as src, zipfile.ZipFile(con_directorios, "w") as dst:
        manifest = json.loads(src.read(MANIFEST_ARCNAME))
        dst.writestr(f"{backup_service.DOCS_ARCNAME}/", b"")
        dst.writestr(f"{backup_service.DOCS_ARCNAME}/sub/", b"")
        for info in src.infolist():
            if info.filename != MANIFEST_ARCNAME:
                dst.writestr(info.filename, src.read(info.filename))
        dst.writestr(anidado, payload)
        manifest["files"][anidado] = hashlib.sha256(payload).hexdigest()
        dst.writestr(MANIFEST_ARCNAME, json.dumps(manifest))

    doc.write_bytes(b"contenido alterado")
    session.close()
    BackupService(settings, session).restore_backup(con_directorios, confirm=True)
    session.expire_all()

    assert session.scalars(select(Asset)).one().code == "EUR"
    assert doc.read_bytes() == b"contenido original"
    assert (settings.documents_dir / "sub" / "otra.txt").read_bytes() == payload


def test_restore_revierte_documentos_si_falla_la_copia(
    services: Any, settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    session.add(Asset(code="EUR", name="Euro", asset_type="fiat"))
    session.commit()
    doc = settings.documents_dir / "nota.txt"
    doc.write_bytes(b"version respaldada")

    archive = services.backup.create_backup()
    doc.write_bytes(b"version actual")

    docs_root = settings.documents_dir.resolve()
    real_mkdir = Path.mkdir

    def mkdir_con_fallo_en_documentos(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == docs_root:
            raise OSError("recreación de documentos fallida")
        real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir_con_fallo_en_documentos)
    session.close()

    with pytest.raises(OSError, match="recreación de documentos fallida"):
        BackupService(settings, session).restore_backup(archive, confirm=True)

    assert doc.read_bytes() == b"version actual"
    assert not (settings.backup_dir.parent / "previous_documents").exists()
    with sqlite3.connect(settings.database_url.split(":///", 1)[-1]) as connection:
        assert connection.execute("SELECT code FROM assets").fetchall() == [("EUR",)]
