"""Retirada automática del plan temporal al completar todas las fases."""

from __future__ import annotations

from pathlib import Path

from crypto_manager.config.plan_lifecycle import (
    PLAN_REL_PATH,
    STATUS_REL_PATH,
    all_phases_completed,
    cleanup_completed_plan,
)


def _status(phase_statuses: dict[int, str]) -> str:
    lines = ["# Estado de las fases", "", "| Fase | Estado | Contenido |", "| --- | --- | --- |"]
    for phase in sorted(phase_statuses):
        lines.append(f"| {phase} · Fase {phase} | {phase_statuses[phase]} | Detalle |")
    return "\n".join(lines) + "\n"


def _setup(root: Path, status_text: str) -> Path:
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / STATUS_REL_PATH).write_text(status_text, encoding="utf-8")
    plan = root / PLAN_REL_PATH
    plan.write_text("# Plan temporal\n", encoding="utf-8")
    (root / "README.md").write_text(
        "## Documentación\n- [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) — plan\n",
        encoding="utf-8",
    )
    (root / "AGENTS.md").write_text(
        "| [docs/IMPLEMENTATION-PLAN.md](docs/IMPLEMENTATION-PLAN.md) | Plan |\n",
        encoding="utf-8",
    )
    return plan


def test_plan_permanece_mientras_quede_fase_pendiente(tmp_path: Path) -> None:
    statuses = {n: "**Implementada**" for n in range(1, 6)}
    statuses[6] = "Pendiente"
    plan = _setup(tmp_path, _status(statuses))

    assert all_phases_completed(_status(statuses)) is False
    assert cleanup_completed_plan(tmp_path) is False
    assert plan.is_file()


def test_plan_se_elimina_solo_cuando_todas_las_fases_estan_implementadas(tmp_path: Path) -> None:
    statuses = {n: ("**Implementada y verificada**" if n == 1 else "**Implementada**") for n in range(1, 7)}
    plan = _setup(tmp_path, _status(statuses))

    assert all_phases_completed(_status(statuses)) is True
    assert cleanup_completed_plan(tmp_path) is True
    assert not plan.exists()
    assert "IMPLEMENTATION-PLAN.md" not in (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "IMPLEMENTATION-PLAN.md" not in (tmp_path / "AGENTS.md").read_text(encoding="utf-8")


def test_plan_faltante_es_no_op(tmp_path: Path) -> None:
    statuses = {n: "Implementada" for n in range(1, 7)}
    (tmp_path / "docs").mkdir(parents=True, exist_ok=True)
    (tmp_path / STATUS_REL_PATH).write_text(_status(statuses), encoding="utf-8")

    assert cleanup_completed_plan(tmp_path) is False


def test_fase_parcial_o_ausente_no_elimina_plan(tmp_path: Path) -> None:
    parcial = {n: "Implementada" for n in range(1, 7)}
    parcial[4] = "Parcial"
    plan = _setup(tmp_path, _status(parcial))
    assert cleanup_completed_plan(tmp_path) is False
    assert plan.is_file()

    incompleto = {n: "Implementada" for n in range(1, 6)}
    assert cleanup_completed_plan(tmp_path) is False
    assert plan.is_file()
