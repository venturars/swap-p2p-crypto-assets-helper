"""Configuración de logging con redacción de tokens, claves y contraseñas."""

from __future__ import annotations

import logging
import re

_SECRET_KEYWORDS = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|"
    r"password|passwd|private[_-]?key|authorization|bearer)\b"
)

_REDACTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|token|secret|"
        r"password|passwd|private[_-]?key|authorization)\b"
        r"\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\r\n,;]+)"
    ),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-+/=]{8,}"),
    re.compile(r"\b0x[a-fA-F0-9]{64}\b"),
    re.compile(r"\bsk-[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"),
)


def redact_text(text: str) -> str:
    """Sustituye patrones de credenciales por *** sin conservar su valor."""
    result = text
    for pattern in _REDACTION_PATTERNS:
        if pattern.pattern.startswith(r"(?i)\b(api"):
            result = pattern.sub(r"\1=***", result)
        else:
            result = pattern.sub("***", result)
    return result


class RedactingFilter(logging.Filter):
    """Filtro que redacta credenciales en mensajes y argumentos de logging."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = str(record.msg)
            record.msg = redact_text(message)
            if record.args:
                if _SECRET_KEYWORDS.search(message):
                    record.msg = re.sub(
                        r"%\([^)]+\)?[sdif]|%[sdif]", "***", record.msg
                    )
                    record.args = ()
                elif isinstance(record.args, dict):
                    record.args = {
                        key: redact_text(str(value))
                        for key, value in record.args.items()
                    }
                else:
                    record.args = tuple(redact_text(str(arg)) for arg in record.args)
        except Exception:  # pragma: no cover - el logging nunca debe romper la app
            record.msg = "***"
            record.args = ()
        return True


def configure_logging(level: str = "INFO") -> logging.Logger:
    """Configura el logger raíz con el filtro de redacción; no loguea settings."""
    root = logging.getLogger()
    numeric_level = getattr(logging, str(level).upper(), logging.INFO)
    root.setLevel(numeric_level)

    redacting = RedactingFilter()
    if not any(isinstance(f, RedactingFilter) for f in root.filters):
        root.addFilter(redacting)
    for handler in root.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())

    if not root.handlers:
        handler = logging.StreamHandler()
        handler.setLevel(numeric_level)
        handler.addFilter(RedactingFilter())
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(handler)

    return logging.getLogger("crypto_manager")
