"""Esquemas de entrada para la confirmación manual de vinculaciones."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

ReconciliationSource = Literal["bank", "cash", "chain"]


class ReconciliationLink(BaseModel):
    """Confirmación explícita de un enlace entre una operación y un movimiento."""

    model_config = ConfigDict(extra="forbid")

    operation_id: StrictStr
    source: ReconciliationSource
    movement_id: StrictInt = Field(gt=0)
    reason: str = ""

    @field_validator("operation_id")
    @classmethod
    def required_operation(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("operation_id es obligatorio")
        return cleaned
