"""Fecha de última actualización AIS: aviso informativo sin bloqueo ni datos personales."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.banking.enable_banking import EnableBankingProvider
from crypto_manager.config.settings import Settings
from crypto_manager.models import AuditLog, SyncHistory
from crypto_manager.operations.banking_sync_status import last_sync_status
from crypto_manager.operations.service import BankSyncService

_REF = date(2026, 12, 27)


def _ahora_menos(dias: int) -> datetime:
    """Mediodía UTC de hace ``dias`` días respecto a ``_REF``."""
    return datetime(2026, 12, 27, 12, tzinfo=UTC) - timedelta(days=dias)


def _sincronizacion(
    session: Session,
    *,
    provider: str,
    finished_at: datetime | None,
    status: str = "success",
    source_type: str = "bank",
    checkpoint: dict[str, Any] | None = None,
) -> None:
    fila = SyncHistory(
        source_type=source_type,
        provider=provider,
        target="prueba",
        status=status,
        finished_at=finished_at,
    )
    if checkpoint is not None:  # sin checkpoint, la columna queda en SQL NULL
        fila.checkpoint = checkpoint
    session.add(fila)
    session.flush()


def test_sin_sincronizacion_ais_devuelve_none_sin_error(session: Session) -> None:
    # CB-01 y escenario 5: sin fecha, sin días y con mensaje, sin lanzar errores.
    status = last_sync_status(session, today=_REF)
    assert status["last_sync_date"] is None
    assert status["days_since"] is None
    assert status["source"] is None
    assert status["last_sync_at"] is None
    assert status["message"] == "Todavía no hay ninguna sincronización AIS correcta."


def test_informa_fecha_origen_y_dias_de_la_ultima_sincronizacion_ais(session: Session) -> None:
    # Escenario 4: fecha en Europe/Madrid, origen ais y días transcurridos.
    finished = datetime(2026, 12, 26, 8, 30, tzinfo=UTC)
    _sincronizacion(session, provider="enable_banking", finished_at=finished)
    status = last_sync_status(session, today=_REF)
    assert status["source"] == "ais"
    assert status["last_sync_date"] == date(2026, 12, 26)
    assert status["last_sync_at"] == finished
    assert status["days_since"] == 1
    assert status["message"] == "Última actualización: 2026-12-26."


def test_mensaje_solo_contiene_la_fecha(session: Session) -> None:
    # RGPD-01 y RGPD-02: sin contrapartes, importes ni IBAN.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(3))
    status = last_sync_status(session, today=_REF)
    assert status["message"] == "Última actualización: 2026-12-24."
    assert set(status) == {
        "as_of",
        "last_sync_at",
        "last_sync_date",
        "source",
        "days_since",
        "message",
    }


def test_no_bloquea_aunque_la_sincronizacion_sea_antigua(session: Session) -> None:
    # Escenario 3 y RF-05: más de 90 días no produce error ni bloqueo.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(200))
    status = last_sync_status(session, today=_REF)
    assert status["days_since"] == 200
    assert status["source"] == "ais"


def test_ignora_sincronizaciones_no_correctas(session: Session) -> None:
    # CB-02: solo success cuenta.
    _sincronizacion(session, provider="enable_banking", status="error", finished_at=_ahora_menos(1))
    _sincronizacion(session, provider="enable_banking", finished_at=None)
    assert last_sync_status(session, today=_REF)["last_sync_date"] is None


def test_ignora_importaciones_csv_historicas(session: Session) -> None:
    # CB-03: las filas de sync_history de provider revolut no cuentan.
    _sincronizacion(session, provider="revolut", finished_at=_ahora_menos(0))
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(10))
    status = last_sync_status(session, today=_REF)
    assert status["source"] == "ais"
    assert status["days_since"] == 10


def test_fecha_en_europe_madrid(session: Session) -> None:
    # CB-04: 23:30 UTC del 27 de diciembre ya es 28 de diciembre en Madrid.
    finished = datetime(2026, 12, 27, 23, 30, tzinfo=UTC)
    _sincronizacion(session, provider="enable_banking", finished_at=finished)
    status = last_sync_status(session, today=date(2026, 12, 28))
    assert status["last_sync_date"] == date(2026, 12, 28)
    assert status["last_sync_date"] != finished.date()
    assert status["days_since"] == 0
    assert status["last_sync_at"] == finished


def test_usa_la_sincronizacion_mas_reciente(session: Session) -> None:
    # La fila con id menor es la más reciente por finished_at: el criterio no es el id.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(2))
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(10))
    assert last_sync_status(session, today=_REF)["days_since"] == 2


def test_fallo_posterior_no_cambia_la_ultima_correcta(session: Session) -> None:
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(3))
    _sincronizacion(session, provider="enable_banking", status="error", finished_at=_ahora_menos(0))
    status = last_sync_status(session, today=_REF)
    assert status["last_sync_date"] == date(2026, 12, 24)
    assert status["days_since"] == 3


def test_estado_de_sesion_ais_no_cuenta(session: Session) -> None:
    # RF-06 y CB-02: authorized y revoked no son sincronización correcta.
    _sincronizacion(
        session,
        provider="enable_banking",
        status="authorized",
        checkpoint={"session_id": "sesion-1"},
        finished_at=_ahora_menos(0),
    )
    _sincronizacion(
        session,
        provider="enable_banking",
        status="revoked",
        checkpoint={"session_id": "sesion-1", "revoked_at": "2026-12-27T11:00:00Z"},
        finished_at=_ahora_menos(1),
    )
    status = last_sync_status(session, today=_REF)
    assert status["last_sync_at"] is None
    assert status["source"] is None


def test_no_escribe_ni_audita(session: Session) -> None:
    # RNF-06: lectura pura.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(1))
    session.flush()
    antes_sync = len(session.scalars(select(SyncHistory)).all())
    antes_audit = session.scalar(select(func.count()).select_from(AuditLog))

    last_sync_status(session, today=_REF)

    assert not session.new and not session.dirty and not session.deleted
    assert len(session.scalars(select(SyncHistory)).all()) == antes_sync
    assert session.scalar(select(func.count()).select_from(AuditLog)) == antes_audit


def test_servicio_expone_last_sync_status(settings: Settings, session: Session) -> None:
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(0))
    status = BankSyncService(session, settings).last_sync_status(today=_REF)
    assert status["days_since"] == 0
    assert not hasattr(BankSyncService, "coverage")
    assert not hasattr(BankSyncService, "import_statement")


def test_proveedor_carga_la_sesion_ais_mas_reciente(settings: Settings, session: Session) -> None:
    # La sesión AIS se carga desde la última fila con checkpoint no nulo.
    _sincronizacion(
        session,
        provider="enable_banking",
        status="authorized",
        checkpoint={"session_id": "sesion-antigua"},
        finished_at=_ahora_menos(10),
    )
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(2))
    _sincronizacion(
        session,
        provider="enable_banking",
        status="authorized",
        checkpoint={"session_id": "sesion-nueva"},
        finished_at=_ahora_menos(1),
    )
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(0))
    proveedor = EnableBankingProvider(settings, session)
    assert proveedor._session_id == "sesion-nueva"


def test_antiguedad_no_bloquea_autorizacion_ni_sincronizacion(
    settings: Settings, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Escenario 3 y RF-05: con la última sincronización de hace 200 días, ni la autorización
    # ni completar y sincronizar lanzan error de cobertura. El proveedor se simula: sin red.
    _sincronizacion(session, provider="enable_banking", finished_at=_ahora_menos(200))
    servicio = BankSyncService(session, settings)
    llamadas: list[str] = []

    def autorizacion(*_a: Any, **_k: Any) -> dict[str, Any]:
        llamadas.append("autorizacion")
        return {"url": "https://sca.example/autorizar"}

    def completar(code: str) -> None:
        llamadas.append(f"completar:{code}")

    def sincronizar(*_a: Any, **_k: Any) -> dict[str, Any]:
        llamadas.append("sincronizar")
        return {"inserted": 0, "duplicates": 0}

    monkeypatch.setattr(servicio.provider, "start_authorization", autorizacion)
    monkeypatch.setattr(servicio.provider, "complete_authorization", completar)
    monkeypatch.setattr(servicio.provider, "sync_transactions", sincronizar)
    monkeypatch.setattr(servicio.provider, "get_connection_status", lambda: {"state": "ok"})

    assert servicio.start_authorization()["url"] == "https://sca.example/autorizar"
    resultado = servicio.complete_and_sync("CODIGO-PRUEBA")
    assert resultado["sync"] == {"inserted": 0, "duplicates": 0}
    assert llamadas == ["autorizacion", "completar:CODIGO-PRUEBA", "sincronizar"]
    assert servicio.last_sync_status(today=_REF)["days_since"] == 200
