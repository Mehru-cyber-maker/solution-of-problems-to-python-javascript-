"""Scenario file format (FR-8, FR-13): YAML validated by a Pydantic schema.

A scenario is a reproducible script: an optional normal-flight prelude, then one or more attack
phases, each with a type, duration, target drone, attacker endpoint and type-specific parameters.
A ``seed`` makes a run reproducible; the dataset matrix varies seeds and parameters across runs so
the traffic is not trivially separable (a too-easy dataset gives accuracy an examiner won't trust).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from attacks.config import Role
from dronenet_common import AttackType


class AttackerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sys_id: int = Field(ge=1, le=255, description="source sys_id the attacker stamps on its frames")
    port: int = Field(
        ge=1, le=65535, description="attacker's own UDP source port on the local host"
    )


class PhaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attack_type: AttackType
    duration_s: float = Field(gt=0)
    target_sys_id: int = Field(ge=1, le=255)
    attacker: AttackerSpec
    role: Role | None = Field(
        default=None, description="override the attack's default injection side"
    )
    rate_hz: float | None = Field(
        default=None, gt=0, description="packets/s where the attack uses a rate"
    )
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("attack_type")
    @classmethod
    def _not_normal(cls, v: AttackType) -> AttackType:
        if v == AttackType.NORMAL:
            raise ValueError(
                "attack_type 'normal' is produced by the normal-flight generator, not a phase"
            )
        return v


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scenario_id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    description: str = ""
    seed: int = 0
    normal_prelude_s: float = Field(
        default=0.0, ge=0, description="seconds of normal flight before phase 1"
    )
    phases: list[PhaseSpec] = Field(min_length=1)


def load_scenario(path: str | Path) -> Scenario:
    """Load and validate a scenario YAML file; raises on anything the schema rejects."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: scenario file must be a YAML mapping, got {type(data).__name__}")
    return Scenario.model_validate(data)
