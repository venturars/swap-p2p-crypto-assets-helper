"""Rutas del proyecto a partir de la ubicación del paquete."""

from __future__ import annotations

from pathlib import Path


def project_root() -> Path:
    """Devuelve la raíz del repositorio a partir de la ubicación del paquete."""
    return Path(__file__).resolve().parents[3]
