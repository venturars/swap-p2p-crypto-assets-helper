"""Retirada automática del plan de implantación cuando terminan todas las fases."""

from __future__ import annotations

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

PLAN_REL_PATH = Path("docs/IMPLEMENTATION-PLAN.md")
STATUS_REL_PATH = Path("docs/status.md")
REFERENCE_FILES = (Path("README.md"), Path("AGENTS.md"))
PLANNED_PHASES = frozenset({1, 2, 3, 4, 5, 6})
_PHASE_ROW = re.compile(r"^\|\s*([1-9]\d*)\s*·")
_COMPLETED = re.compile(r"\bimplementad[ao]s?\b", re.IGNORECASE)


def project_root() -> Path:
    """Devuelve la raíz del repositorio a partir de la ubicación del paquete."""
    return Path(__file__).resolve().parents[3]


def all_phases_completed(status_text: str) -> bool:
    """Indica si `docs/status.md` marca todas las fases planificadas como implementadas."""
    found: dict[int, str] = {}
    for line in status_text.splitlines():
        match = _PHASE_ROW.match(line)
        if match is None:
            continue
        phase = int(match.group(1))
        columns = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(columns) >= 2:
            found[phase] = columns[1]

    if not PLANNED_PHASES.issubset(found):
        return False
    return all(_COMPLETED.search(found[phase]) for phase in PLANNED_PHASES)


def cleanup_completed_plan(root: Path | None = None) -> bool:
    """Elimina el plan temporal y sus enlaces si todas las fases están implementadas.

    No se invoca desde ningún cuaderno. No toca nada mientras quede una fase
    pendiente, parcial o sin fila en `docs/status.md`.
    """
    base = Path(root) if root is not None else project_root()
    status_path = base / STATUS_REL_PATH
    if not status_path.is_file():
        return False
    if not all_phases_completed(status_path.read_text(encoding="utf-8")):
        return False

    plan_path = base / PLAN_REL_PATH
    removed = False
    if plan_path.is_file():
        plan_path.unlink()
        removed = True
        logger.info("Plan de implantación completado: %s eliminado", PLAN_REL_PATH)

    needle = PLAN_REL_PATH.as_posix()
    for rel in REFERENCE_FILES:
        ref_path = base / rel
        if not ref_path.is_file():
            continue
        lines = ref_path.read_text(encoding="utf-8").splitlines(keepends=True)
        kept = [line for line in lines if needle not in line]
        if len(kept) != len(lines):
            ref_path.write_text("".join(kept), encoding="utf-8")

    return removed
