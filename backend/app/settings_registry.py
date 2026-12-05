"""Admin settings: one typed definition per key (FR-26, FR-35, ADR-0008).

The ``settings`` table holds the values; this registry is the only place that says which keys
exist, their type, bounds and default, and which service reads them. The settings API rejects
unknown keys and out-of-range values, so whatever is stored is always valid for its readers.

Readers and how a change takes effect without a restart:

- ``detection.*`` -> the ML inference service, through a full snapshot on ``mav:settings``
  (:func:`detection_snapshot`), written after every change and once when the backend starts;
  the agent's ``run_anomaly_model`` / ``decide`` read the same keys from the database per run.
- ``approvals.*`` / ``blocks.*`` -> the approval workflow, read per request.
- ``agent.*`` -> the agent, read at the start of every run.
"""

from __future__ import annotations

import logging
import math
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Setting
from dronenet_common import SCHEMA_VERSION, AttackType, DetectionSettings, streams

if TYPE_CHECKING:
    from app.deps import AppState

log = logging.getLogger("backend.settings")
SNAPSHOT_LOCK = 1_578_627_192  # pg_advisory_xact_lock key: read + publish one snapshot at a time

Kind = Literal["threshold", "int", "bool"]
Consumer = Literal["ml", "approvals", "agent"]

ATTACK_TYPES: tuple[str, ...] = tuple(t.value for t in AttackType if t is not AttackType.NORMAL)
RULES: tuple[str, ...] = (
    "unknown_sysid_command",
    "sysid_two_endpoints",
    "telemetry_physics",
    "replayed_command",
)


@dataclass(frozen=True)
class SettingDef:
    key: str
    kind: Kind
    default: Any
    description: str
    consumer: Consumer
    nullable: bool = False
    minimum: float | None = None
    maximum: float | None = None

    def validate(self, value: Any) -> Any:
        """The value to store; raises ValueError with a message an admin can act on."""
        if value is None:
            if self.nullable:
                return None
            raise ValueError(f"{self.key} cannot be null")
        if self.kind == "bool":
            if not isinstance(value, bool):
                raise ValueError(f"{self.key} must be true or false")
            return value
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(f"{self.key} must be a number")
        if self.kind == "int":
            if isinstance(value, float) and not value.is_integer():
                raise ValueError(f"{self.key} must be a whole number")
            value = int(value)
        else:
            value = float(value)
            if not math.isfinite(value):
                raise ValueError(f"{self.key} must be finite")
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"{self.key} must be at least {self.minimum:g}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"{self.key} must be at most {self.maximum:g}")
        return value

    def schema(self) -> dict[str, Any]:
        """For the settings page: how to render and bound the input."""
        return {
            "kind": self.kind,
            "nullable": self.nullable,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "default": self.default,
            "consumer": self.consumer,
        }


def _threshold(key: str, description: str) -> SettingDef:
    return SettingDef(key, "threshold", None, description, "ml", True, 0.01, 1.0)


DEFINITIONS: tuple[SettingDef, ...] = (
    _threshold(
        "detection.xgb_threshold",
        "Classifier attack-probability threshold (1 - P(normal)); null = model bundle",
    ),
    _threshold(
        "detection.iforest_threshold", "Isolation Forest anomaly-score threshold; null = bundle"
    ),
    *(
        _threshold(
            f"detection.threshold.{t}",
            f"Classifier threshold when the predicted type is {t}; null = detection.xgb_threshold",
        )
        for t in ATTACK_TYPES
    ),
    SettingDef(
        "detection.rules.unknown_sysid_command",
        "bool",
        True,
        "Fast-path rule: an unknown sys_id sending a command alerts at once",
        "ml",
    ),
    SettingDef(
        "detection.rules.sysid_two_endpoints",
        "bool",
        True,
        "Fast-path rule: one sys_id seen from two endpoints, interleaved, alerts at once",
        "ml",
    ),
    SettingDef(
        "detection.rules.telemetry_physics",
        "bool",
        True,
        "Fast-path rule: physically inconsistent telemetry (altitude, attitude, battery) alerts",
        "ml",
    ),
    SettingDef(
        "detection.rules.replayed_command",
        "bool",
        True,
        "Fast-path rule: a command frame seen before, re-sent from a foreign endpoint, alerts",
        "ml",
    ),
    SettingDef(
        "approvals.ttl_min",
        "int",
        15,
        "Minutes before a pending approval expires",
        "approvals",
        minimum=1,
        maximum=1440,
    ),
    SettingDef(
        "approvals.four_eyes",
        "bool",
        True,
        "Four-eyes rule: the person who requested a block cannot approve it",
        "approvals",
    ),
    SettingDef(
        "blocks.ttl_min",
        "int",
        60,
        "Minutes before an approved block expires unless renewed",
        "approvals",
        minimum=1,
        maximum=10080,
    ),
    SettingDef(
        "agent.max_steps",
        "int",
        12,
        "Maximum agent steps per run",
        "agent",
        minimum=1,
        maximum=100,
    ),
    SettingDef(
        "agent.token_budget",
        "int",
        60000,
        "Maximum LLM tokens per agent run",
        "agent",
        minimum=1000,
        maximum=2_000_000,
    ),
)
REGISTRY: dict[str, SettingDef] = {d.key: d for d in DEFINITIONS}
DETECTION_KEYS: tuple[str, ...] = tuple(d.key for d in DEFINITIONS if d.consumer == "ml")


def validate_changes(values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """(clean values, errors by key). Unknown keys are errors."""
    clean: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for key, value in values.items():
        d = REGISTRY.get(key)
        if d is None:
            errors[key] = "unknown setting"
            continue
        try:
            clean[key] = d.validate(value)
        except ValueError as exc:
            errors[key] = str(exc)
    return clean, errors


async def read(
    db: AsyncSession, keys: Iterable[str] | None = None, *, fallback: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Current values. A key with no row (or an invalid stored value) gets ``fallback[key]`` if
    given, else the registry default."""
    wanted = list(REGISTRY) if keys is None else list(keys)
    fallback = fallback or {}
    rows = {
        s.key: s.value
        for s in (await db.execute(select(Setting).where(Setting.key.in_(wanted)))).scalars()
    }
    out: dict[str, Any] = {}
    for key in wanted:
        d = REGISTRY[key]
        default = fallback.get(key, d.default)
        if key not in rows:
            out[key] = default
            continue
        try:
            out[key] = d.validate(rows[key])
        except ValueError:
            out[key] = default  # never act on a value the registry would not accept
    return out


async def value(db: AsyncSession, key: str) -> Any:
    return (await read(db, [key]))[key]


def detection_snapshot(values: dict[str, Any], ts: float) -> DetectionSettings:
    """The ``mav:settings`` entry for the current detection settings (a full snapshot)."""
    return DetectionSettings(
        schema_version=SCHEMA_VERSION,
        settings_id=uuid.uuid4(),
        ts=ts,
        xgb_threshold=values.get("detection.xgb_threshold"),
        iforest_threshold=values.get("detection.iforest_threshold"),
        attack_thresholds={  # type: ignore[arg-type]
            t: values.get(f"detection.threshold.{t}") for t in ATTACK_TYPES
        },
        rules={  # type: ignore[arg-type]
            r: bool(values.get(f"detection.rules.{r}", True)) for r in RULES
        },
    )


def attack_thresholds(values: dict[str, Any]) -> dict[str, float]:
    """Per-type classifier thresholds that are set (attack type -> threshold)."""
    return {
        t: float(v)
        for t in ATTACK_TYPES
        if (v := values.get(f"detection.threshold.{t}")) is not None
    }


async def publish_snapshot(state: AppState) -> bool:
    """Write the current detection settings to ``mav:settings``; True on success.

    Read and XADD happen under one advisory lock, so the newest stream entry always reflects the
    newest committed settings, even when two admins save at the same moment. On failure the
    snapshot is marked due again and the sweep retries; the ML service keeps its last snapshot.
    """
    if state.redis is None:
        state.settings_dirty = True
        return False
    try:
        async with state.sessions() as db, db.begin():
            await db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": SNAPSHOT_LOCK})
            snapshot = detection_snapshot(await read(db, DETECTION_KEYS), float(state.clock()))
            sid = await state.redis.xadd(
                streams.SETTINGS,
                streams.encode_entry(snapshot),
                maxlen=streams.MAXLEN[streams.SETTINGS],
                approximate=True,
            )
    except Exception as exc:
        state.settings_dirty = True
        log.warning(
            "mav:settings unavailable; the snapshot will be retried",
            extra={"error": str(exc)[:200]},
        )
        return False
    state.settings_dirty = False
    state.metrics.settings_published.inc()
    log.info(
        "detection settings published",
        extra={
            "settings_id": str(snapshot.settings_id),
            "stream_id": sid.decode() if isinstance(sid, bytes) else str(sid),
        },
    )
    return True
