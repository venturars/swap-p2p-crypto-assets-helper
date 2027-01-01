"""Sincronización con la sesión AIS ya autorizada: `sync_now`, errores y resultado en la UI.

Usa dobles del proveedor AIS; no hay red ni Enable Banking.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import ipywidgets as widgets
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from crypto_manager.banking.enable_banking import EnableBankingError
from crypto_manager.config.settings import Settings
from crypto_manager.models import BankAccount, BankTransaction, SyncHistory
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.service import BankSyncService
from crypto_manager.ui import bank_explorer


def _walk(widget: widgets.Widget):
    yield widget
    for child in getattr(widget, "children", ()) or ():
        yield from _walk(child)


def _html(root: widgets.Widget) -> str:
    return "".join(w.value for w in _walk(root) if isinstance(w, widgets.HTML))


def _boton(root: widgets.Widget, label: str) -> widgets.Button:
    for widget in _walk(root):
        if isinstance(widget, widgets.Button) and widget.description == label:
            return widget
    raise AssertionError(f"No se encontró botón {label!r}")


class _ProveedorSync:
    """Doble del proveedor AIS: sesión configurable y sincronización simulada."""

    def __init__(
        self,
        settings: Settings,
        *,
        has_session: bool = True,
        error: Exception | None = None,
        session: Session | None = None,
        escribe: bool = False,
    ) -> None:
        self.settings = settings
        self.has_session = has_session
        self.error = error
        self.session = session
        self.escribe = escribe
        self.llamadas_sync: list[str] = []
        self.llamadas_auth: list[str] = []

    def get_connection_status(self) -> dict[str, Any]:
        return {"provider": "enable_banking", "has_session": self.has_session}

    def sync_transactions(self, *, strategy: str | None = None, **_: Any) -> dict[str, Any]:
        self.llamadas_sync.append(str(strategy))
        if self.error is not None:
            raise self.error
        if self.escribe and self.session is not None:
            cuenta = self.session.scalars(select(BankAccount)).first()
            self.session.add(
                BankTransaction(
                    account_id=cuenta.id,
                    booking_date=date(2026, 7, 1),
                    description="Contraparte Nueva",
                    counterparty_name="Contraparte Nueva",
                    amount_eur=Decimal("15.00"),
                    currency="EUR",
                    status="completed",
                    direction="incoming",
                    fingerprint="sync-ui-1",
                )
            )
            self.session.add(
                SyncHistory(
                    source_type="bank",
                    provider="enable_banking",
                    target="prueba",
                    status="success",
                    finished_at=datetime.now(UTC),
                )
            )
            self.session.flush()
        return {"creadas": 1 if self.escribe else 0, "actualizadas": 0}

    def complete_authorization(self, code: str) -> dict[str, Any]:
        self.llamadas_auth.append(code)
        return {}


def _servicio_con(proveedor: _ProveedorSync) -> type[BankSyncService]:
    """Subclase del servicio que usa el doble en lugar del proveedor real."""

    class ServicioDoble(BankSyncService):
        def __init__(self, session: Session, settings: Any) -> None:
            self.session = session
            # El doble escribe con la sesión del servicio, como el proveedor real.
            proveedor.session = session
            self.provider = proveedor  # type: ignore[assignment]

    return ServicioDoble


def _cuenta(session: Session) -> BankAccount:
    cuenta = BankAccount(provider="revolut", name="Cuenta de prueba", currency="EUR")
    session.add(cuenta)
    session.flush()
    return cuenta


# --- Servicio ---


def test_sync_now_reutiliza_la_sesion_sin_codigo(settings: Settings, session: Session) -> None:
    proveedor = _ProveedorSync(settings, has_session=True)
    servicio = BankSyncService(session, settings)
    servicio.provider = proveedor  # type: ignore[assignment]

    resultado = servicio.sync_now()

    assert proveedor.llamadas_sync == ["longest"]
    assert proveedor.llamadas_auth == [], "no debe canjear ningún código"
    assert resultado["status"]["has_session"] is True
    assert resultado["sync"] == {"creadas": 0, "actualizadas": 0}


def test_sync_now_sin_sesion_lanza_error_claro(settings: Settings, session: Session) -> None:
    proveedor = _ProveedorSync(settings, has_session=False)
    servicio = BankSyncService(session, settings)
    servicio.provider = proveedor  # type: ignore[assignment]

    with pytest.raises(DomainError) as error:
        servicio.sync_now()

    assert error.value.code == "SIN_SESION_AIS"
    assert "Iniciar autorización" in error.value.message
    assert proveedor.llamadas_sync == [], "no debe llamar a la sincronización del proveedor"


def test_sync_now_devuelve_solo_estado_y_contadores(settings: Settings, session: Session) -> None:
    cuenta = _cuenta(session)
    session.commit()
    proveedor = _ProveedorSync(settings, has_session=True, session=session, escribe=False)
    servicio = BankSyncService(session, settings)
    servicio.provider = proveedor  # type: ignore[assignment]
    antes = session.scalar(select(func.count()).select_from(BankTransaction))

    resultado = servicio.sync_now(strategy="shortest")

    # RGPD-01: solo estado y contadores, sin filas ni movimientos en el diccionario.
    assert set(resultado) == {"status", "sync"}
    assert "transactions" not in resultado and "movimientos" not in resultado
    assert proveedor.llamadas_sync == ["shortest"]
    # RNF-02: el servicio no crea registros propios.
    assert session.scalar(select(func.count()).select_from(BankTransaction)) == antes
    assert cuenta.id is not None


def test_sync_now_no_cambia_la_regla_de_ultima_actualizacion(
    settings: Settings, session: Session
) -> None:
    # RF-03: la fecha de la última sincronización es informativa y no bloquea la sincronización.
    session.add(
        SyncHistory(
            source_type="bank",
            provider="enable_banking",
            target="antigua",
            status="success",
            finished_at=datetime(2020, 1, 1, tzinfo=UTC),
        )
    )
    session.commit()
    proveedor = _ProveedorSync(settings, has_session=True)
    servicio = BankSyncService(session, settings)
    servicio.provider = proveedor  # type: ignore[assignment]

    servicio.sync_now()

    assert proveedor.llamadas_sync == ["longest"]
    assert servicio.last_sync_status()["last_sync_date"] is not None


# --- Explorador: resultado, errores y saneado ---


def test_boton_sincronizar_refresca_resumen_fecha_y_lista(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    # Escenario 3 y RF-04: tras «Sincronizar» la UI refresca resumen, fecha y lista.
    _cuenta(session)
    session.commit()
    proveedor = _ProveedorSync(settings, has_session=True, session=session, escribe=True)
    monkeypatch.setattr(bank_explorer, "BankSyncService", _servicio_con(proveedor))

    viewer = bank_explorer.build_bank_explorer(settings)
    _boton(viewer, "Aplicar filtros").click()
    assert "Contraparte Nueva" not in _html(viewer)

    _boton(viewer, "Sincronizar").click()

    texto = _html(viewer)
    assert proveedor.llamadas_sync == ["longest"]
    assert "Sincronización AIS" in texto
    assert "Contraparte Nueva" in texto
    assert "<h4>Resumen</h4>" in texto
    assert "Última actualización:" in texto


def test_error_de_sincronizacion_no_cambia_la_lista(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    # Escenario 7 y CB-01: el error llega saneado y la lista y el resumen ya mostrados no cambian.
    cuenta = _cuenta(session)
    session.add(
        BankTransaction(
            account_id=cuenta.id,
            booking_date=date(2026, 6, 1),
            description="Lista Previa",
            counterparty_name="Lista Previa",
            amount_eur=Decimal("4.20"),
            currency="EUR",
            status="completed",
            direction="incoming",
            fingerprint="lista-previa-1",
        )
    )
    session.commit()
    proveedor = _ProveedorSync(
        settings, has_session=True, error=EnableBankingError("El banco rechazó la lectura")
    )
    monkeypatch.setattr(bank_explorer, "BankSyncService", _servicio_con(proveedor))

    viewer = bank_explorer.build_bank_explorer(settings)
    _boton(viewer, "Aplicar filtros").click()
    antes = _html(viewer)
    assert "Lista Previa" in antes and "<h4>Resumen</h4>" in antes

    _boton(viewer, "Sincronizar").click()

    despues = _html(viewer)
    assert "Error al sincronizar por AIS" in despues
    assert "El banco rechazó la lectura" in despues
    assert "Lista Previa" in despues and "<h4>Resumen</h4>" in despues
    assert "Sincronización AIS" not in despues


def test_error_de_sincronizacion_pasa_por_redact_text(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    # RGPD-02: el mensaje de error sale sin el valor del token ni datos de movimientos.
    session.commit()
    proveedor = _ProveedorSync(
        settings,
        has_session=True,
        error=EnableBankingError("fallo en la lectura access_token=SECRETO-XYZ-123 Contraparte"),
    )
    monkeypatch.setattr(bank_explorer, "BankSyncService", _servicio_con(proveedor))

    viewer = bank_explorer.build_bank_explorer(settings)
    _boton(viewer, "Sincronizar").click()

    texto = _html(viewer)
    assert "SECRETO-XYZ-123" not in texto
    assert "access_token=***" in texto


def test_render_error_enmascara_url_y_no_filtra_cuerpo_del_aspsp() -> None:
    """Los avisos del explorador bancario ocultan URLs con clave y texto genérico de HTTP."""
    url = "https://api.enablebanking.com/accounts/acc-1/transactions?key=clave-ais-123"
    texto = bank_explorer.render_error(
        RuntimeError(f"HTTP 400 ({url}) IBAN ES9121000418450200051332")
    )

    assert url not in texto
    assert "clave-ais-123" not in texto
    assert "ES9121000418450200051332" not in texto
    assert "No se pudo completar la acción" in texto


def test_error_sin_sesion_se_muestra_al_titular(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    session.commit()
    proveedor = _ProveedorSync(settings, has_session=False)
    monkeypatch.setattr(bank_explorer, "BankSyncService", _servicio_con(proveedor))

    viewer = bank_explorer.build_bank_explorer(settings)
    _boton(viewer, "Sincronizar").click()

    assert "Iniciar autorización" in _html(viewer)
    assert proveedor.llamadas_sync == []
