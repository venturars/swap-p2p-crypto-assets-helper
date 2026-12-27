"""Retorno local de la autorización AIS de Enable Banking.

Levanta un servidor HTTPS de un solo uso en loopback que recibe el ``code`` (o el
``error``) de la redirección del banco. No guarda la query, no persiste nada y se
apaga tras la primera petición de retorno, tras el plazo o al cerrarlo. El
certificado es autofirmado y se genera con el ``openssl`` del equipo; no usa la
clave de firma JWT.
"""

from __future__ import annotations

import os
import re
import shutil
import ssl
import subprocess
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from crypto_manager.banking.enable_banking import EnableBankingError
from crypto_manager.config.logging import redact_text

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
_CERT_NAME = "localhost.crt"
_KEY_NAME = "localhost.key"
_OPENSSL_ARGS = (
    "req",
    "-x509",
    "-newkey",
    "ec",
    "-pkeyopt",
    "ec_paramgen_curve:prime256v1",
    "-nodes",
    "-days",
    "397",
    "-subj",
    "/CN=localhost",
    "-addext",
    "subjectAltName=IP:127.0.0.1,DNS:localhost",
)
_PAGE_OK = (
    "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'>"
    "<title>Autorización recibida</title></head><body>"
    "<p>Autorización recibida. Puede cerrar esta pestaña y volver a la aplicación.</p>"
    "</body></html>"
)
_PAGE_ERROR = (
    "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'>"
    "<title>Autorización no completada</title></head><body>"
    "<p>La autorización no se completó. Vuelva a la aplicación para ver el motivo.</p>"
    "</body></html>"
)
_PAGE_BAD = (
    "<!DOCTYPE html><html lang='es'><head><meta charset='utf-8'>"
    "<title>Solicitud no válida</title></head><body><p>Solicitud no válida.</p></body></html>"
)


def validate_redirect_url(url: str) -> tuple[int, str]:
    """Valida la URL de retorno y devuelve el puerto y la ruta.

    Exige esquema ``https``, host ``127.0.0.1`` o ``localhost`` y una ruta. Cualquier
    otro valor falla con ``EnableBankingError`` antes de abrir el puerto.
    """
    variable = "ENABLEBANKING_REDIRECT_URL"
    try:
        parts = urlsplit(url or "")
        port = parts.port or 443
    except ValueError as exc:
        raise EnableBankingError(f"Revise {variable}: la URL de retorno no es válida") from exc
    if parts.scheme != "https":
        raise EnableBankingError(f"Revise {variable}: la URL de retorno debe usar https")
    if (parts.hostname or "") not in _LOOPBACK_HOSTS:
        raise EnableBankingError(
            f"Revise {variable}: el host de la URL de retorno debe ser 127.0.0.1 o localhost"
        )
    if not parts.path:
        raise EnableBankingError(f"Revise {variable}: la URL de retorno debe tener ruta")
    return port, parts.path


def _openssl_error(detail: str) -> EnableBankingError:
    return EnableBankingError(
        "No se pudo generar el certificado de retorno con openssl: "
        + redact_text(detail.strip()[:200])
    )


def ensure_local_certificate(cert_dir: Path) -> tuple[Path, Path]:
    """Devuelve ``localhost.crt`` y ``localhost.key`` en ``cert_dir``, generándolos si faltan.

    Si falta uno de los dos, se regeneran ambos. La clave queda con permisos ``0600``.
    No lee ni copia la clave de firma de Enable Banking.
    """
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / _CERT_NAME
    key_path = cert_dir / _KEY_NAME
    if cert_path.is_file() and key_path.is_file():
        os.chmod(key_path, 0o600)
        return cert_path, key_path
    if shutil.which("openssl") is None:
        raise EnableBankingError(
            "No se encontró openssl en el equipo: no se puede generar el certificado de retorno"
        )
    # Crea la clave vacía con 0600 para que openssl la sobrescriba sin ampliar permisos.
    descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(descriptor)
    try:
        completed = subprocess.run(
            [
                "openssl",
                *_OPENSSL_ARGS,
                "-keyout",
                str(key_path),
                "-out",
                str(cert_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise _openssl_error(str(exc)) from exc
    if completed.returncode != 0:
        raise _openssl_error(completed.stderr or f"código {completed.returncode}")
    os.chmod(key_path, 0o600)
    return cert_path, key_path


class _CallbackServer(HTTPServer):
    """Servidor HTTP que no resuelve el nombre del host en el bind (evita DNS inversa)."""

    callback: LocalCallback

    def server_bind(self) -> None:
        super(HTTPServer, self).server_bind()
        self.server_name = "127.0.0.1"
        self.server_port = self.server_address[1]


class _CallbackHandler(BaseHTTPRequestHandler):
    """Atiende la ruta de retorno; ninguna otra petición apaga el servidor."""

    server: _CallbackServer

    def do_GET(self) -> None:  # noqa: N802 - nombre fijado por http.server
        callback = self.server.callback
        parts = urlsplit(self.path)
        if parts.path != callback.path:
            self._respond(404, _PAGE_BAD)
            return
        query = parse_qs(parts.query, keep_blank_values=True)
        received_state = _first(query, "state")
        if received_state is not None and received_state != callback.state:
            self._respond(400, _PAGE_BAD)
            return
        error = _first(query, "error")
        code = _first(query, "code")
        if not error and not code:
            self._respond(400, _PAGE_BAD)
            return
        callback._deliver(code=None if error else code, error=error)
        self._respond(200, _PAGE_ERROR if error else _PAGE_OK)

    def _respond(self, status: int, body: str) -> None:
        payload = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """No registra nada: la query contiene el código de autorización."""


def _first(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    if not values:
        return None
    return values[0]


_SAFE_ERROR = re.compile(r"[^A-Za-z0-9_\-]")


@dataclass
class LocalCallback:
    """Servidor de retorno de un solo uso; ``wait_code`` espera el ``code`` del banco."""

    redirect_url: str
    port: int
    path: str
    state: str
    timeout_seconds: int
    cert_path: Path
    key_path: Path
    _server: _CallbackServer | None = field(default=None, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)
    _event: threading.Event = field(default_factory=threading.Event, repr=False)
    _stop: threading.Event = field(default_factory=threading.Event, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _code: str | None = field(default=None, repr=False)
    _error: str | None = field(default=None, repr=False)

    def start(self) -> None:
        """Abre el puerto en loopback con TLS y arranca el hilo que atiende peticiones."""
        try:
            server = _CallbackServer(("127.0.0.1", self.port), _CallbackHandler)
        except OSError as exc:
            raise EnableBankingError(
                f"El puerto {self.port} de ENABLEBANKING_REDIRECT_URL está ocupado o no "
                "se puede abrir; libérelo o cambie la URL de retorno"
            ) from exc
        try:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(certfile=self.cert_path, keyfile=self.key_path)
            server.socket = context.wrap_socket(server.socket, server_side=True)
        except (OSError, ssl.SSLError) as exc:
            server.server_close()
            raise EnableBankingError(
                "No se pudo cargar el certificado de retorno; revise localhost.crt y localhost.key"
            ) from exc
        server.callback = self
        server.timeout = 1
        self._server = server
        self._thread = threading.Thread(
            target=self._serve, name="enable-banking-callback", daemon=True
        )
        self._thread.start()

    def _serve(self) -> None:
        server = self._server
        if server is None:
            return
        try:
            while not self._stop.is_set() and not self._event.is_set():
                try:
                    server.handle_request()
                except OSError:
                    # Un handshake fallido de un cliente no debe tumbar el servidor.
                    continue
        finally:
            server.server_close()

    def _deliver(self, *, code: str | None, error: str | None) -> None:
        """Guarda el primer resultado recibido; las peticiones siguientes se ignoran."""
        with self._lock:
            if self._event.is_set():
                return
            self._code = code
            self._error = error
            self._event.set()

    def wait_code(self, timeout: float) -> str:
        """Espera el ``code`` del banco y cierra el servidor al terminar."""
        try:
            arrived = self._event.wait(timeout)
            if not arrived:
                raise EnableBankingError(
                    "Se agotó el tiempo de espera del retorno de autorización; "
                    "use el campo de código SCA o vuelva a iniciar la autorización"
                )
            if self._error is not None:
                safe = _SAFE_ERROR.sub("", self._error)[:64] or "desconocido"
                raise EnableBankingError(f"El banco no completó la autorización (motivo: {safe})")
            if not self._code:
                raise EnableBankingError("El retorno de autorización no trae código")
            return self._code
        finally:
            self.close()

    def close(self) -> None:
        """Cierra el servidor y espera al hilo; es idempotente."""
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        server = self._server
        if server is not None:
            server.server_close()


def start_local_callback(
    redirect_url: str,
    *,
    cert_dir: Path,
    state: str,
    timeout_seconds: int,
) -> LocalCallback:
    """Valida la URL, asegura el certificado y arranca el servidor de retorno."""
    port, path = validate_redirect_url(redirect_url)
    cert_path, key_path = ensure_local_certificate(cert_dir)
    callback = LocalCallback(
        redirect_url=redirect_url,
        port=port,
        path=path,
        state=state,
        timeout_seconds=timeout_seconds,
        cert_path=cert_path,
        key_path=key_path,
    )
    callback.start()
    return callback
