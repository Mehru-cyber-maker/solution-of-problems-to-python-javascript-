"""Validate data against the JSON Schemas in ``contracts/`` (the source of truth).

Every service's contract test uses :func:`validate` on what it produces.
The contracts directory is found via ``DRONENET_CONTRACTS_DIR`` or by walking up from this file.
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

__all__ = ["ValidationError", "contracts_dir", "load_schema", "validate", "validator"]


@cache
def contracts_dir() -> Path:
    env = os.environ.get("DRONENET_CONTRACTS_DIR")
    if env:
        path = Path(env)
        if not (path / "defs.schema.json").is_file():
            raise FileNotFoundError(f"DRONENET_CONTRACTS_DIR={env} has no defs.schema.json")
        return path
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "contracts"
        if (candidate / "defs.schema.json").is_file():
            return candidate
    raise FileNotFoundError("contracts/ not found; set DRONENET_CONTRACTS_DIR")


def load_schema(name: str) -> dict[str, Any]:
    """Load ``contracts/<name>.schema.json``."""
    path = contracts_dir() / f"{name}.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def _registry() -> Registry:
    # Schemas reference each other by file name (e.g. "defs.schema.json#/$defs/uuid"),
    # so each one is registered under its file name.
    resources = [
        (
            path.name,
            Resource.from_contents(json.loads(path.read_text("utf-8")), DRAFT202012),
        )
        for path in sorted(contracts_dir().glob("*.schema.json"))
    ]
    return Registry().with_resources(resources)


@cache
def validator(name: str) -> Draft202012Validator:
    schema = load_schema(name)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=_registry())


def validate(name: str, instance: Any) -> None:
    """Raise :class:`ValidationError` (best match) if ``instance`` violates contract ``name``."""
    errors = sorted(validator(name).iter_errors(instance), key=lambda e: list(e.path))
    if errors:
        raise errors[0]
