"""Cobertura de ramas de error, acciones del tablero y arranque local simulado."""

from __future__ import annotations

import runpy
import threading
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import ipywidgets as widgets
import pytest
import requests
from sqlalchemy import select

from crypto_manager.config.settings import Settings, get_settings
from crypto_manager.models import Document
from crypto_manager.ui import dashboard, launcher
from crypto_manager.ui.dashboard import _date_to_utc, _parse_decimal, build_dashboard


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


def _click(tab: widgets.Tab, label: str, capsys: pytest.CaptureFixture[str]) -> str:
    _button(tab, label).click()
    return capsys.readouterr().out


def test_parse_decimal_valida_campos_obligatorios_y_formato() -> None:
    assert _parse_decimal("   ", "EUR") is None
    with pytest.raises(ValueError, match="EUR es obligatorio"):
        _parse_decimal("", "EUR", required=True)
    with pytest.raises(ValueError, match="Cantidad debe ser un número decimal válido") as error:
        _parse_decimal("abc", "Cantidad")
    assert isinstance(error.value.__cause__, InvalidOperation)
    assert _parse_decimal("1234,56", "EUR") == Decimal("1234.56")


def test_date_to_utc_normaliza_datetimes_naive_y_aware() -> None:
    naive = datetime(2026, 6, 1, 12, 30)
    assert _date_to_utc(naive) == datetime(2026, 6, 1, 12, 30, tzinfo=UTC)
    aware = datetime(2026, 6, 1, 12, 30, tzinfo=UTC)
    assert _date_to_utc(aware) == aware
    assert _date_to_utc(date(2026, 6, 1)) == datetime(2026, 6, 1, tzinfo=UTC)
    assert _date_to_utc(None) is None


def test_rollback_y_redaccion_de_errores_en_callbacks(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tab = build_dashboard(settings)
    salida = _click(tab, "Añadir movimiento", capsys)
    assert "Error: Importe EUR es obligatorio" in salida

    token = "token-jupyter-super-secreto-123456"
    monkeypatch.setattr(
        dashboard.CashService,
        "add_movement",
        MagicMock(side_effect=ValueError(f"fallo de red con token={token}")),
    )
    _by_description(tab, widgets.Text, "Importe EUR").value = "10.00"
    salida = _click(tab, "Añadir movimiento", capsys)
    # RNF-13: una excepción que no es de dominio ni de validación muestra el mensaje genérico,
    # sin su texto original, con o sin credenciales.
    assert (
        "Error: No se pudo completar la acción. Revisa los datos y vuelve a intentarlo." in salida
    )
    assert token not in salida


def test_error_sqlalchemy_con_token_no_sale_en_el_tablero(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # RNF-13: SQLAlchemy incluye los parámetros de la fila; si llevan un token, no sale ni
    # el token ni los parámetros: solo el mensaje genérico.
    from sqlalchemy.exc import OperationalError

    tab = build_dashboard(settings)
    token = "token-jupyter-sql-987654"
    original = OperationalError(
        "INSERT INTO cash_movements (counterparty_reference) VALUES (?)",
        {"p1": f"token={token}"},
        Exception("database is locked"),
    )
    monkeypatch.setattr(
        dashboard.CashService,
        "add_movement",
        MagicMock(side_effect=original),
    )
    _by_description(tab, widgets.Text, "Importe EUR").value = "10.00"
    salida = _click(tab, "Añadir movimiento", capsys)
    assert (
        "Error: No se pudo completar la acción. Revisa los datos y vuelve a intentarlo." in salida
    )
    assert token not in salida
    assert "[parameters" not in salida
    assert "database is locked" not in salida


def test_render_cash_sin_movimientos_muestra_mensaje(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    tab = build_dashboard(settings)
    _click(tab, "Actualizar efectivo", capsys)
    html_values = [widget.value for widget in _walk(tab) if isinstance(widget, widgets.HTML)]
    assert "<p><b>Saldo efectivo EUR:</b> 0.00</p>" in html_values
    assert "<p>No hay movimientos de efectivo.</p>" in html_values


def test_boton_tipo_ecb_calcula_quote_y_admite_eur_vacio(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        dashboard.FrankfurterFxClient,
        "get_rate",
        lambda self, rate_date: {
            "date": rate_date,
            "base": "EUR",
            "quote": "USD",
            "rate": Decimal("1.1000000000"),
            "source": "frankfurter",
            "provider": "ecb",
        },
    )
    tab = build_dashboard(settings)
    _by_description(tab, widgets.Text, "EUR").value = "100.00"
    salida = _click(tab, "Tipo ECB", capsys)
    assert "Tipo EUR/USD" in salida
    assert "(frankfurter/ecb)" in salida
    assert _by_description(tab, widgets.Text, "Cambio").value == "1.1000000000"
    assert Decimal(_by_description(tab, widgets.Text, "Cantidad").value) == Decimal("107.250000")
    assert Decimal(_by_description(tab, widgets.Text, "Comisión activo").value) == Decimal(
        "2.750000"
    )

    _by_description(tab, widgets.Text, "EUR").value = ""
    salida = _click(tab, "Tipo ECB", capsys)
    assert "Tipo EUR/USD" in salida
    assert _by_description(tab, widgets.Text, "Cambio").value == "1.1000000000"


def test_clasificacion_fiscal_y_borrado_requieren_id(
    settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    tab = build_dashboard(settings)
    _by_description(tab, widgets.Text, "Operación ID").value = "   "
    assert "Indica el ID de la operación" in _click(tab, "Cambiar clasificación", capsys)
    _by_description(tab, widgets.Text, "Documento ID").value = "   "
    assert "Indica el ID del documento" in _click(tab, "Descargar / vista previa", capsys)
    assert "Indica el ID del documento" in _click(tab, "Eliminar", capsys)


def test_subida_de_documento_acepta_dict_y_contenido_no_bytes(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    session: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tab = build_dashboard(settings)
    upload = _by_description(tab, widgets.FileUpload, "Seleccionar")
    assert "Selecciona un fichero antes de subir" in _click(tab, "Subir", capsys)

    # El widget valida el trait como tupla; se inyecta el formato dict que maneja _uploaded_bytes.
    monkeypatch.setitem(
        upload._trait_values, "value", {"name": "desde-diccionario.txt", "content": b"texto dict"}
    )
    salida = _click(tab, "Subir", capsys)
    assert "Documento guardado:" in salida

    monkeypatch.setitem(
        upload._trait_values,
        "value",
        {"name": "desde-bytearray.txt", "content": bytearray(b"texto bytearray")},
    )
    salida = _click(tab, "Subir", capsys)
    assert "Documento guardado:" in salida

    nombres = set(session.scalars(select(Document.original_filename)).all())
    assert nombres == {"desde-diccionario.txt", "desde-bytearray.txt"}


def test_descarga_de_pdf_muestra_enlace(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    session: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from IPython.display import FileLink

    tab = build_dashboard(settings)
    upload = _by_description(tab, widgets.FileUpload, "Seleccionar")
    upload.value = (
        {
            "name": "justificante.pdf",
            "type": "application/pdf",
            "size": 14,
            "content": b"%PDF-1.4\n%%EOF\n",
            "last_modified": datetime.now(UTC),
        },
    )
    _click(tab, "Subir", capsys)
    doc = session.scalars(select(Document)).one()

    enlaces: list[Any] = []
    monkeypatch.setattr("IPython.display.display", lambda obj: enlaces.append(obj))
    _by_description(tab, widgets.Text, "Documento ID").value = doc.id
    _click(tab, "Descargar / vista previa", capsys)
    assert len(enlaces) == 1
    assert isinstance(enlaces[0], FileLink)
    assert doc.storage_path in enlaces[0].path


class _RetornoFalso:
    """Retorno local simulado: el hilo espera hasta que lo cierran; no entrega código."""

    redirect_url = "https://127.0.0.1:8889/"
    timeout_seconds = 30

    def __init__(self) -> None:
        self.liberar = threading.Event()

    def wait_code(self, timeout: float) -> str:
        self.liberar.wait(timeout)
        raise RuntimeError("Retorno cerrado sin código")

    def close(self) -> None:
        self.liberar.set()


def test_acciones_de_banca_ais_con_servicio_simulado(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    servicio = MagicMock()
    servicio.status.return_value = {"linked": True}
    retorno = _RetornoFalso()
    servicio.start_local_authorization.return_value = {
        "url": "https://sca.example/authorizar",
        "callback": retorno,
        "timeout_seconds": 30,
    }
    servicio.sync_now.return_value = {"sync": "sincronizado"}
    monkeypatch.setattr(dashboard, "BankSyncService", lambda *_args, **_kwargs: servicio)

    tab = build_dashboard(settings)
    assert "Estado AIS:" in _click(tab, "Estado AIS", capsys)
    salida = _click(tab, "Iniciar autorización", capsys)
    assert "https://sca.example/authorizar" in salida
    assert "certificado autofirmado" in salida
    servicio.start_local_authorization.assert_called_once()
    # El retorno de la prueba se cierra sin código: el hilo termina sin sincronizar.
    retorno.close()
    for hilo in threading.enumerate():
        if hilo.name == "bank-local-callback":
            hilo.join(5)
    servicio.complete_and_sync.assert_not_called()

    # El botón Sincronizar usa la sesión ya autorizada, sin campo de código.
    assert not [
        w for w in _walk(tab) if isinstance(w, widgets.Text) and w.description == "Código SCA"
    ]
    salida = _click(tab, "Sincronizar", capsys)
    assert "Sincronización AIS: sincronizado" in salida
    servicio.sync_now.assert_called_once_with()
    assert "Sesión AIS revocada" in _click(tab, "Revocar sesión", capsys)
    servicio.disconnect.assert_called_once()


def test_write_env_token_ignora_fallo_de_chmod(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("APP_ENV=test\nJUPYTER_TOKEN=antiguo\n", encoding="utf-8")
    original = Path.chmod

    def fallar_chmod(_self: Path, _mode: int) -> None:
        raise OSError("chmod no soportado")

    try:
        Path.chmod = fallar_chmod  # type: ignore[method-assign]
        launcher._write_env_token(env_path, "nuevo-token")
    finally:
        Path.chmod = original  # type: ignore[method-assign]
    contenido = env_path.read_text(encoding="utf-8")
    assert "JUPYTER_TOKEN=nuevo-token\n" in contenido
    assert "antiguo" not in contenido


def test_server_ready_devuelve_true_y_false_sin_servidor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        launcher.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=200)
    )
    assert launcher._server_ready(8899, "token-prueba", timeout=0.2) is True

    monkeypatch.setattr(launcher.requests, "get", MagicMock(side_effect=requests.ConnectionError))
    monkeypatch.setattr(launcher.time, "sleep", lambda _seconds: None)
    assert launcher._server_ready(8899, "token-prueba", timeout=0.001) is False


def test_start_jupyterlab_simula_proceso_navegador_y_espera(
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg = settings.model_copy(update={"jupyter_port": 8890, "jupyter_token": "token-prueba"})
    proceso = MagicMock(pid=4321)
    popen = MagicMock(return_value=proceso)
    ready = MagicMock(return_value=True)
    browser = MagicMock()
    ensure = MagicMock(return_value="token-prueba")
    monkeypatch.setattr(launcher, "get_settings", lambda: cfg)
    monkeypatch.setattr(launcher, "ensure_jupyter_token", ensure)
    monkeypatch.setattr(launcher.subprocess, "Popen", popen)
    monkeypatch.setattr(launcher, "_server_ready", ready)
    monkeypatch.setattr(launcher.webbrowser, "open", browser)

    assert launcher.start_jupyterlab(settings=cfg) == 4321
    ensure.assert_called_once_with(cfg)
    ready.assert_called_once_with(8890, "token-prueba")
    browser.assert_called_once_with(launcher.dashboard_url(8890, "token-prueba"))
    args, kwargs = popen.call_args
    assert args[0] == launcher.jupyter_command(cfg)
    assert kwargs["cwd"] == launcher.ui_root()
    assert kwargs["env"]["JUPYTER_TOKEN"] == "token-prueba"
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] is launcher.subprocess.DEVNULL
    assert "token-prueba" not in capsys.readouterr().out

    assert launcher.start_jupyterlab(open_browser=False) == 4321
    assert browser.call_count == 1

    ready.return_value = False
    with pytest.raises(RuntimeError, match="JupyterLab no respondió"):
        launcher.start_jupyterlab(settings=cfg)


def test_bloque_main_arranca_con_entorno_simulado(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JUPYTER_TOKEN", "token-prueba-main")
    get_settings.cache_clear()
    monkeypatch.setattr(launcher.subprocess, "Popen", MagicMock(pid=9999))
    monkeypatch.setattr(launcher.webbrowser, "open", MagicMock())
    monkeypatch.setattr(
        launcher.requests, "get", lambda *_a, **_k: SimpleNamespace(status_code=200)
    )
    namespace = runpy.run_path(str(Path(launcher.__file__)), run_name="__main__")
    assert namespace["start_jupyterlab"] is not None
