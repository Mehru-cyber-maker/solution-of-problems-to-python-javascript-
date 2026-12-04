"""Contract-valid test data: recorded fixture messages, alerts and agent steps."""

from __future__ import annotations

import json
import uuid
from itertools import islice
from pathlib import Path
from typing import Any

from dronenet_common import SCHEMA_VERSION, AgentStep, Alert, MavMessage, streams

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "fixtures" / "synthetic_normal_3drones.jsonl"


def fixture_messages(n: int | None = None) -> list[tuple[str, MavMessage]]:
    """(stream id, message) pairs from the committed synthetic 3-drone recording."""
    with FIXTURE.open(encoding="utf-8") as f:
        lines = islice(f, n) if n is not None else f
        out = []
        for line in lines:
            rec = json.loads(line)
            out.append((rec["id"], MavMessage.model_validate(rec["msg"])))
    return out


def make_message(stream_id: str, ts: float, **changes: Any) -> MavMessage:
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "ts": ts,
        "drone_id": 1,
        "src_ip": "127.0.0.1",
        "src_port": 14999,
        "dst_port": 14560,
        "sys_id": 42,
        "comp_id": 190,
        "seq": 7,
        "msg_id": 76,
        "msg_type": "COMMAND_LONG",
        "length": 33,
        "signed": False,
        "payload": {"command": 400, "param1": 1.0},
        "direction": "gcs_to_drone",
    }
    return MavMessage.model_validate(base | changes)


def make_alert(evidence: list[str], **changes: Any) -> Alert:
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "alert_id": str(uuid.uuid4()),
        "ts": 1_764_756_010.0,
        "drone_id": 1,
        "attack_type": "command_injection",
        "score": 0.91,
        "evidence_msg_ids": evidence,
        "shap_top_features": [["unknown_sys_id_count", 0.61], ["unsigned_command_count", 0.2]],
        "model_version": "xgb-2026-12-03-7912",
        "affected_components": ["cmp_fc"],
        "status": "open",
    }
    return Alert.model_validate(base | changes)


def make_step(run_id: uuid.UUID, seq: int, **changes: Any) -> AgentStep:
    base: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "step_id": str(uuid.uuid4()),
        "run_id": str(run_id),
        "seq": seq,
        "ts": 1_764_756_020.0 + seq,
        "mode": "investigation",
        "node": "gather",
        "kind": "tool_call",
        "summary": f"step {seq}",
        "data": {"tool": "get_recent_packets"},
    }
    return AgentStep.model_validate(base | changes)


async def xadd(redis: Any, stream: str, model: Any, stream_id: str = "*") -> str:
    sid = await redis.xadd(stream, streams.encode_entry(model), id=stream_id)
    return sid.decode() if isinstance(sid, bytes) else str(sid)


async def persist(
    state: Any,
    messages: list[tuple[str, MavMessage]] | None = None,
    alerts: list[Alert] | None = None,
) -> None:
    """Write entries exactly as the stream consumers do (same handlers, one transaction)."""
    from app.consumers import make_alert_handler, persist_messages

    async with state.sessions() as db, db.begin():
        if messages:
            await persist_messages(db, messages)
        if alerts:
            await make_alert_handler(state)(db, [(f"{i}-0", a) for i, a in enumerate(alerts)])
