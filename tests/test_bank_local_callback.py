"""Retorno local de la autorización AIS: servidor HTTPS de loopback, servicio y explorador.

Las pruebas usan un puerto libre real en 127.0.0.1, el `openssl` del equipo y dobles del
proveedor AIS; no hay red ni Enable Banking.
"""

from __future__ import annotations

import ast
import shutil
import socket
import ssl
import stat
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import ipywidgets as widgets
import pytest
from pydantic import ValidationError
from sqlalchemy.orm import Session

from crypto_manager.banking import local_callback
from crypto_manager.banking.enable_banking import EnableBankingError
from crypto_manager.banking.local_callback import (
    ensure_local_certificate,
    start_local_callback,
    validate_redirect_url,
)
from crypto_manager.config.settings import Settings
from crypto_manager.operations.errors import DomainError
from crypto_manager.operations.service import BankSyncService
from crypto_manager.ui import bank_explorer, dashboard

OPENSSL = shutil.which("openssl")
requiere_openssl = pytest.mark.skipif(OPENSSL is None, reason="openssl no está en el equipo")
RUTA = "/retorno"


# --- Utilidades ---


def _puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _puerto_disponible(port: int) -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
    except OSError:
        return False
    return True


def _contexto_cliente() -> ssl.SSLContext:
    contexto = ssl.create_default_context()
    contexto.check_hostname = False
    contexto.verify_mode = ssl.CERT_NONE
    return contexto


def _get(url: str) -> tuple[int, str]:
    """Hace un GET al servidor de prueba y devuelve el estado y el cuerpo, sin seguir redirecciones."""
    try:
        with urllib.request.urlopen(url, context=_contexto_cliente(), timeout=5) as respuesta:
            return respuesta.status, respuesta.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def _url(port: int, ruta: str = RUTA) -> str:
    return f"https://127.0.0.1:{port}{ruta}"


def _arrancar(tmp_path: Path, port: int, *, state: str = "S1", timeout: int = 30) -> Any:
    return start_local_callback(
        _url(port),
        cert_dir=tmp_path / "enablebanking",
        state=state,
        timeout_seconds=timeout,
    )


# --- Dobles para el servicio y el explorador ---


class _ProveedorFalso:
    def __init__(self, settings: Settings, *, error: Exception | None = None) -> None:
        self.settings = settings
        self.error = error
        self.llamadas: list[dict[str, Any]] = []

    def start_authorization(
        self, *, redirect_url: str | None = None, state: str | None = None
    ) -> dict[str, Any]:
        self.llamadas.append({"redirect_url": redirect_url, "state": state})
        if self.error is not None:
            raise self.error
        return {"url": "https://sca.example/autorizar"}


def _servicio(
    session: Session,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    error: Exception | None = None,
) -> tuple[BankSyncService, _ProveedorFalso]:
    clave = tmp_path / "enablebanking" / "private.key"
    clave.parent.mkdir(parents=True, exist_ok=True)
    clave.write_bytes(b"CLAVE-DE-FIRMA-JWT")
    monkeypatch.setattr(settings, "enable_banking_private_key_path", clave)
    monkeypatch.setattr(settings, "enable_banking_redirect_url", _url(_puerto_libre()))
    monkeypatch.setattr(settings, "enable_banking_callback_timeout_seconds", 30)
    service = BankSyncService(session, settings)
    proveedor = _ProveedorFalso(settings, error=error)
    service.provider = proveedor  # type: ignore[assignment]
    return service, proveedor


class _CallbackFalso:
    """Retorno simulado: espera hasta que el hilo lo libera o lo cierran."""

    redirect_url = "https://127.0.0.1:8889/"
    timeout_seconds = 30

    def __init__(self, codigo: str = "CODIGO-UI") -> None:
        self.codigo = codigo
        self.cerrado = False
        self.liberar = threading.Event()

    def wait_code(self, timeout: float) -> str:
        self.liberar.wait(timeout)
        if self.cerrado:
            raise EnableBankingError("Retorno cerrado antes de recibir código")
        return self.codigo

    def close(self) -> None:
        self.cerrado = True
        self.liberar.set()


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


def _hilos_retorno() -> None:
    for hilo in threading.enumerate():
        if hilo.name == "bank-local-callback":
            hilo.join(5)


def _explorador_con_servicio(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    *,
    start: Any,
    completar: Any = None,
    codigos: list[str] | None = None,
) -> widgets.VBox:
    """Explorador cuyo servicio simula el inicio local y la sincronización."""
    registro = codigos if codigos is not None else []

    class ServicioFalso(BankSyncService):
        def start_local_authorization(self) -> dict[str, Any]:
            return start()

        def complete_and_sync(self, code: str, *, strategy: str = "longest") -> dict[str, Any]:
            registro.append(code)
            if completar is not None:
                return completar(code)
            return {"status": {}, "sync": {"creadas": 1}}

    monkeypatch.setattr(bank_explorer, "BankSyncService", ServicioFalso)
    return bank_explorer.build_bank_explorer(settings)


# --- URL de retorno ---


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8889/",
        "https://ejemplo.com:8889/",
        "https://192.168.1.10:8889/",
        "https://127.0.0.1:8889",
        "",
        "no-es-una-url",
    ],
)
def test_rechaza_url_no_local_o_sin_https(url: str) -> None:
    with pytest.raises(EnableBankingError, match="ENABLEBANKING_REDIRECT_URL"):
        validate_redirect_url(url)


def test_acepta_localhost_y_loopback_con_puerto_y_ruta() -> None:
    assert validate_redirect_url("https://127.0.0.1:8889/") == (8889, "/")
    assert validate_redirect_url("https://localhost:9000/retorno") == (9000, "/retorno")
    assert validate_redirect_url("https://localhost/retorno") == (443, "/retorno")


# --- Certificado ---


@requiere_openssl
def test_genera_certificado_con_clave_0600_y_lo_reutiliza(tmp_path: Path) -> None:
    carpeta = tmp_path / "enablebanking"
    carpeta.mkdir()
    (carpeta / "private.key").write_bytes(b"CLAVE-DE-FIRMA-JWT")

    cert, clave = ensure_local_certificate(carpeta)
    assert cert.name == "localhost.crt" and clave.name == "localhost.key"
    assert stat.S_IMODE(clave.stat().st_mode) == 0o600
    texto = subprocess.run(
        [OPENSSL, "x509", "-in", str(cert), "-noout", "-text"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "IP Address:127.0.0.1" in texto and "DNS:localhost" in texto

    # La clave de firma JWT no se lee ni se copia.
    assert clave.read_bytes() != b"CLAVE-DE-FIRMA-JWT"
    assert (carpeta / "private.key").read_bytes() == b"CLAVE-DE-FIRMA-JWT"

    contenido = (cert.read_bytes(), clave.read_bytes())
    ensure_local_certificate(carpeta)
    assert (cert.read_bytes(), clave.read_bytes()) == contenido
    assert stat.S_IMODE(clave.stat().st_mode) == 0o600


@requiere_openssl
def test_falta_un_fichero_regenera_los_dos(tmp_path: Path) -> None:
    carpeta = tmp_path / "enablebanking"
    cert, clave = ensure_local_certificate(carpeta)
    clave_anterior = clave.read_bytes()
    cert_anterior = cert.read_bytes()
    cert.unlink()

    cert, clave = ensure_local_certificate(carpeta)
    assert clave.read_bytes() != clave_anterior
    assert cert.read_bytes() != cert_anterior
    assert stat.S_IMODE(clave.stat().st_mode) == 0o600


def test_sin_openssl_falla_con_domain_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    monkeypatch.setattr(local_callback.shutil, "which", lambda _nombre: None)
    with pytest.raises(EnableBankingError, match="openssl"):
        start_local_callback(
            _url(_puerto_libre()),
            cert_dir=tmp_path / "enablebanking",
            state="S1",
            timeout_seconds=30,
        )
    assert not (tmp_path / "enablebanking" / "localhost.key").exists()

    # Desde el servicio, el mismo fallo es un DomainError y no hay URL SCA.
    service, proveedor = _servicio(session, settings, tmp_path, monkeypatch)
    with pytest.raises(DomainError) as error:
        service.start_local_authorization()
    assert error.value.code == "RETORNO_LOCAL_NO_DISPONIBLE"
    assert proveedor.llamadas == []


# --- Servidor de retorno ---


@requiere_openssl
def test_recibe_code_por_https_y_se_apaga(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port, state="S1")
    try:
        status, _ = _get(_url(port) + "?code=CODIGO-OK&state=S1")
        assert status == 200
        assert callback.wait_code(5) == "CODIGO-OK"
    finally:
        callback.close()
    assert not callback._thread.is_alive()
    assert _puerto_disponible(port)


@requiere_openssl
def test_error_del_banco_no_devuelve_codigo(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port, state="S1")
    status, _ = _get(_url(port) + "?error=access_denied&state=S1")
    assert status == 200
    with pytest.raises(EnableBankingError, match="access_denied") as error:
        callback.wait_code(5)
    assert "CODIGO" not in str(error.value)
    assert not callback._thread.is_alive()
    assert _puerto_disponible(port)


@requiere_openssl
def test_timeout_sin_retorno_cierra_el_servidor(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port, timeout=30)
    with pytest.raises(EnableBankingError, match="tiempo"):
        callback.wait_code(0.3)
    assert not callback._thread.is_alive()
    assert _puerto_disponible(port)


@requiere_openssl
def test_puerto_ocupado_falla_con_mensaje_claro(tmp_path: Path) -> None:
    port = _puerto_libre()
    ocupador = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        ocupador.bind(("127.0.0.1", port))
        ocupador.listen(1)
        with pytest.raises(EnableBankingError, match=f"puerto {port}"):
            _arrancar(tmp_path, port)
    finally:
        ocupador.close()


@requiere_openssl
def test_state_distinto_no_acepta_codigo(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port, state="S1")
    try:
        status, cuerpo = _get(_url(port) + "?code=CODIGO-MALO&state=otro")
        assert status == 400
        assert "CODIGO-MALO" not in cuerpo
        status, _ = _get(_url(port) + "?code=CODIGO-OK&state=S1")
        assert status == 200
        assert callback.wait_code(5) == "CODIGO-OK"
    finally:
        callback.close()


@requiere_openssl
def test_ruta_distinta_responde_404_sin_apagar(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port)
    try:
        status, _ = _get(_url(port, "/otra") + "?code=X&state=S1")
        assert status == 404
        status, _ = _get(_url(port) + "?code=CODIGO-OK&state=S1")
        assert status == 200
        assert callback.wait_code(5) == "CODIGO-OK"
    finally:
        callback.close()


@requiere_openssl
def test_sin_code_ni_error_responde_400_sin_apagar(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port)
    try:
        assert _get(_url(port) + "?state=S1")[0] == 400
        assert _get(_url(port) + "?code=&state=S1")[0] == 400
        assert _get(_url(port) + "?code=CODIGO-OK&state=S1")[0] == 200
        assert callback.wait_code(5) == "CODIGO-OK"
    finally:
        callback.close()


@requiere_openssl
def test_escucha_solo_en_loopback(tmp_path: Path) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port)
    try:
        assert callback._server is not None
        assert callback._server.socket.getsockname()[0] == "127.0.0.1"
    finally:
        callback.close()


@requiere_openssl
def test_codigo_no_aparece_en_logs_ni_en_errores(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    port = _puerto_libre()
    callback = _arrancar(tmp_path, port, state="S1")
    _get(_url(port) + "?code=CODIGO-SECRETO-123&state=mal")
    _get(_url(port) + "?code=CODIGO-SECRETO-123&state=S1")
    assert callback.wait_code(5) == "CODIGO-SECRETO-123"

    port_error = _puerto_libre()
    callback_error = _arrancar(tmp_path, port_error, state="S2")
    _get(_url(port_error) + "?error=access_denied&error_description=DESCRIPCION-999&state=S2")
    with pytest.raises(EnableBankingError) as error:
        callback_error.wait_code(5)

    salida = capsys.readouterr()
    texto = salida.out + salida.err + caplog.text + str(error.value)
    assert "CODIGO-SECRETO-123" not in texto
    assert "DESCRIPCION-999" not in texto


@requiere_openssl
def test_nuevo_inicio_cierra_el_listener_anterior(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    """Pulsar otra vez «Iniciar autorización» cierra el servidor anterior antes de abrir el nuevo."""
    retornos: list[_CallbackFalso] = []

    def iniciar() -> dict[str, Any]:
        retorno = _CallbackFalso(codigo=f"CODIGO-{len(retornos) + 1}")
        retornos.append(retorno)
        return {"url": "https://sca.example/x", "callback": retorno, "timeout_seconds": 30}

    codigos: list[str] = []
    viewer = _explorador_con_servicio(monkeypatch, settings, start=iniciar, codigos=codigos)
    boton = _boton(viewer, "Iniciar autorización")
    boton.click()
    boton.click()
    assert retornos[0].cerrado is True
    assert retornos[1].cerrado is False
    retornos[1].liberar.set()
    _hilos_retorno()
    assert codigos == ["CODIGO-2"]


# --- Servicio ---


def test_inicio_local_no_se_bloquea_por_antiguedad_de_la_sincronizacion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    # Sin regla de cobertura: la última sincronización, sea cual sea su fecha, no bloquea.
    llamadas: list[str] = []
    monkeypatch.setattr(
        local_callback,
        "start_local_callback",
        lambda *_a, **_k: llamadas.append("abre") or _CallbackFalso(),
    )
    service, proveedor = _servicio(session, settings, tmp_path, monkeypatch)
    resultado = service.start_local_authorization()
    assert resultado["url"] is not None
    assert llamadas == ["abre"]
    assert proveedor.llamadas


def test_puerto_ocupado_no_muestra_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    service, proveedor = _servicio(session, settings, tmp_path, monkeypatch)
    port = _puerto_libre()
    monkeypatch.setattr(settings, "enable_banking_redirect_url", _url(port))
    ocupador = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        ocupador.bind(("127.0.0.1", port))
        ocupador.listen(1)
        with pytest.raises(DomainError) as error:
            service.start_local_authorization()
    finally:
        ocupador.close()
    assert error.value.code == "RETORNO_LOCAL_NO_DISPONIBLE"
    assert f"puerto {port}" in error.value.message
    assert proveedor.llamadas == []


@requiere_openssl
def test_servicio_traduce_error_local_a_domain_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    def fallo(*_a: Any, **_k: Any) -> None:
        raise EnableBankingError("El puerto 8889 está ocupado")

    monkeypatch.setattr(local_callback, "start_local_callback", fallo)
    service, proveedor = _servicio(session, settings, tmp_path, monkeypatch)
    with pytest.raises(DomainError) as error:
        service.start_local_authorization()
    assert error.value.code == "RETORNO_LOCAL_NO_DISPONIBLE"
    assert "8889" in error.value.message
    assert proveedor.llamadas == []


@requiere_openssl
def test_servicio_pasa_state_al_proveedor_y_el_retorno_lo_acepta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    service, proveedor = _servicio(session, settings, tmp_path, monkeypatch)
    resultado = service.start_local_authorization()
    callback = resultado["callback"]
    try:
        assert resultado["url"] == "https://sca.example/autorizar"
        assert resultado["timeout_seconds"] == 30
        enviado = proveedor.llamadas[0]
        assert enviado["redirect_url"] == callback.redirect_url
        assert enviado["state"]
        port = callback.port
        status, _ = _get(_url(port) + f"?code=CODIGO-SERVICIO&state={enviado['state']}")
        assert status == 200
        assert callback.wait_code(5) == "CODIGO-SERVICIO"
    finally:
        callback.close()


@requiere_openssl
def test_fallo_de_url_sca_cierra_el_retorno(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session: Session, settings: Settings
) -> None:
    service, _ = _servicio(
        session, settings, tmp_path, monkeypatch, error=EnableBankingError("sin URL")
    )
    port = _puerto_libre()
    monkeypatch.setattr(settings, "enable_banking_redirect_url", _url(port))
    with pytest.raises(EnableBankingError):
        service.start_local_authorization()
    assert _puerto_disponible(port)


# --- Configuración ---


def test_timeout_configurable_fuera_de_rango_falla(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ENABLEBANKING_CALLBACK_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("ENABLE_BANKING_CALLBACK_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("ENABLEBANKING_REDIRECT_URL", raising=False)
    monkeypatch.delenv("ENABLE_BANKING_REDIRECT_URL", raising=False)

    defecto = Settings(_env_file=None)
    assert defecto.enable_banking_callback_timeout_seconds == 300
    assert defecto.enable_banking_redirect_url == "https://127.0.0.1:8889/"

    for valor in ("29", "901"):
        monkeypatch.setenv("ENABLEBANKING_CALLBACK_TIMEOUT_SECONDS", valor)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)

    for valor in ("30", "900"):
        monkeypatch.setenv("ENABLEBANKING_CALLBACK_TIMEOUT_SECONDS", valor)
        assert Settings(_env_file=None).enable_banking_callback_timeout_seconds == int(valor)


# --- Explorador ---


def test_ui_no_importa_banking() -> None:
    ruta = Path(bank_explorer.__file__)
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    modulos: list[str] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.ImportFrom) and nodo.module:
            modulos.append(nodo.module)
        elif isinstance(nodo, ast.Import):
            modulos.extend(alias.name for alias in nodo.names)
    assert not [m for m in modulos if m.startswith("crypto_manager.banking")]


def test_ui_completa_sincronizacion_con_el_code_del_hilo(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    retorno = _CallbackFalso(codigo="CODIGO-UI")
    codigos: list[str] = []
    viewer = _explorador_con_servicio(
        monkeypatch,
        settings,
        start=lambda: {
            "url": "https://sca.example/ui",
            "callback": retorno,
            "timeout_seconds": 30,
        },
        codigos=codigos,
    )
    _boton(viewer, "Iniciar autorización").click()
    texto = _html(viewer)
    assert "https://sca.example/ui" in texto
    assert "certificado autofirmado" in texto
    assert "Esperando el retorno local" in texto

    retorno.liberar.set()
    _hilos_retorno()
    assert codigos == ["CODIGO-UI"]
    assert "Autorización completada y sincronizada" in _html(viewer)
    assert "CODIGO-UI" not in _html(viewer)


def test_tablero_inicia_retorno_local_sin_campo_manual(
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
    session: Session,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """RF-12: la pestaña Banca usa el retorno local y no tiene campo de código manual."""
    retorno = _CallbackFalso(codigo="CODIGO-TABLERO")
    codigos: list[str] = []

    class ServicioFalso(BankSyncService):
        def start_local_authorization(self) -> dict[str, Any]:
            return {
                "url": "https://sca.example/tablero",
                "callback": retorno,
                "timeout_seconds": 30,
            }

        def complete_and_sync(self, code: str, *, strategy: str = "longest") -> dict[str, Any]:
            codigos.append(code)
            return {"status": {}, "sync": {"creadas": 1}}

    monkeypatch.setattr(dashboard, "BankSyncService", ServicioFalso)
    tab = dashboard.build_dashboard(settings)

    _boton(tab, "Iniciar autorización").click()
    salida = capsys.readouterr().out
    assert "https://sca.example/tablero" in salida
    assert "certificado autofirmado" in salida

    # Sin respaldo manual: el botón Sincronizar sustituye al campo de código.
    assert _boton(tab, "Sincronizar") is not None
    campos = [
        w for w in _walk(tab) if isinstance(w, widgets.Text) and w.description == "Código SCA"
    ]
    assert campos == []

    retorno.liberar.set()
    _hilos_retorno()
    assert codigos == ["CODIGO-TABLERO"]
    assert "Sincronización AIS" in capsys.readouterr().out


def test_tablero_no_importa_banking() -> None:
    ruta = Path(dashboard.__file__)
    arbol = ast.parse(ruta.read_text(encoding="utf-8"))
    modulos: list[str] = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.ImportFrom) and nodo.module:
            modulos.append(nodo.module)
        elif isinstance(nodo, ast.Import):
            modulos.extend(alias.name for alias in nodo.names)
    assert not [m for m in modulos if m.startswith("crypto_manager.banking")]


def test_puerto_ocupado_no_muestra_url_en_la_ui(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    def ocupado() -> dict[str, Any]:
        raise DomainError(
            "El puerto 8889 de ENABLEBANKING_REDIRECT_URL está ocupado",
            code="RETORNO_LOCAL_NO_DISPONIBLE",
        )

    viewer = _explorador_con_servicio(monkeypatch, settings, start=ocupado)
    _boton(viewer, "Iniciar autorización").click()
    texto = _html(viewer)
    assert "ocupado" in texto
    assert "Abre esta URL" not in texto
    assert _boton(viewer, "Sincronizar") is not None


def test_retorno_local_completa_sin_codigo_manual(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, session: Session
) -> None:
    # Escenario 8 y RF-06: el retorno local llama a complete_and_sync(code) y la UI no pide código.
    retorno = _CallbackFalso(codigo="CODIGO-AUTO")
    codigos: list[str] = []
    viewer = _explorador_con_servicio(
        monkeypatch,
        settings,
        start=lambda: {
            "url": "https://sca.example/auto",
            "callback": retorno,
            "timeout_seconds": 30,
        },
        codigos=codigos,
    )
    campos = [
        w for w in _walk(viewer) if isinstance(w, widgets.Text) and "SCA" in str(w.description)
    ]
    assert campos == []

    _boton(viewer, "Iniciar autorización").click()
    retorno.liberar.set()
    _hilos_retorno()

    assert codigos == ["CODIGO-AUTO"]
    texto = _html(viewer)
    assert "Autorización completada y sincronizada" in texto
    assert "respaldo" not in texto.lower()
    assert "CODIGO-AUTO" not in texto
