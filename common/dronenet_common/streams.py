"""Redis stream names, caps and entry encoding (pure functions, no redis dependency).

Encoding (ADR-0001): each stream entry has a single field ``data`` holding the contract as
compact JSON.
The Redis client and consumer-group helpers are added in Phase 3a.
"""

from __future__ import annotations

import json
from typing import Final, TypeVar

from dronenet_common.models import (
    AgentStep,
    Alert,
    Contract,
    Control,
    DetectionSettings,
    Label,
    MavMessage,
)

MESSAGES: Final = "mav:messages"
ALERTS: Final = "mav:alerts"
LABELS: Final = "mav:labels"
CONTROL: Final = "mav:control"
SETTINGS: Final = "mav:settings"  # detection settings snapshots (ADR-0008)
AGENT_STEPS: Final = "agent:steps"

# XADD ... MAXLEN ~ <n>
MAXLEN: Final[dict[str, int]] = {
    MESSAGES: 1_000_000,
    ALERTS: 100_000,
    LABELS: 100_000,
    CONTROL: 100_000,
    SETTINGS: 1_000,
    AGENT_STEPS: 100_000,
}

STREAM_MODELS: Final[dict[str, type[Contract]]] = {
    MESSAGES: MavMessage,
    ALERTS: Alert,
    LABELS: Label,
    CONTROL: Control,
    SETTINGS: DetectionSettings,
    AGENT_STEPS: AgentStep,
}

DATA_FIELD: Final = "data"

M = TypeVar("M", bound=Contract)


def encode_entry(model: Contract) -> dict[str, str]:
    """Contract -> Redis stream fields."""
    return {DATA_FIELD: json.dumps(model.to_json_dict(), separators=(",", ":"), allow_nan=False)}


def decode_entry(model_cls: type[M], fields: dict[str, str] | dict[bytes, bytes]) -> M:
    """Redis stream fields -> validated contract.

    Accepts str or bytes keys and values (redis-py ``decode_responses`` on or off).
    """
    raw: str | bytes | None = None
    for key, value in fields.items():
        if key in (DATA_FIELD, DATA_FIELD.encode()):
            raw = value
    if raw is None:
        raise ValueError(f"stream entry has no '{DATA_FIELD}' field")
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return model_cls.model_validate_json(raw)
