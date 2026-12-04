"""Database rows ⇄ shared contracts. Outputs are built with the ``dronenet_common`` models, so every
message, alert and agent step the API or the agent tools return is validated against the contract.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.api.schemas import (
    AlertOut,
    ApprovalOut,
    BlockOut,
    ControlOut,
    IncidentOut,
    ReportOut,
    SenderTarget,
    epoch,
)
from app.db import models as m
from dronenet_common import SCHEMA_VERSION, AgentStep, Alert, MavMessage, WsMessage


def dt(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=UTC)


def message_row(stream_id: str, msg: MavMessage) -> dict[str, Any]:
    return {
        "ts": dt(msg.ts),
        "msg_id": stream_id,
        "drone_id": msg.drone_id,
        "src_ip": msg.src_ip,
        "src_port": msg.src_port,
        "dst_port": msg.dst_port,
        "sys_id": msg.sys_id,
        "comp_id": msg.comp_id,
        "seq": msg.seq,
        "mav_msg_id": msg.msg_id,
        "msg_type": msg.msg_type,
        "length": msg.length,
        "signed": msg.signed,
        "direction": msg.direction.value,
        "payload": msg.payload,
        "raw_hex": msg.raw_hex,
    }


def message_contract(row: m.Message) -> WsMessage:
    return WsMessage(
        id=row.msg_id,
        msg=MavMessage(
            schema_version=SCHEMA_VERSION,
            ts=row.ts.timestamp(),
            drone_id=row.drone_id,
            src_ip=str(row.src_ip),
            src_port=row.src_port,
            dst_port=row.dst_port,
            sys_id=row.sys_id,
            comp_id=row.comp_id,
            seq=row.seq,
            msg_id=row.mav_msg_id,
            msg_type=row.msg_type,
            length=row.length,
            signed=row.signed,
            payload=row.payload,
            direction=row.direction,  # type: ignore[arg-type]
            raw_hex=row.raw_hex,
        ),
    )


def alert_contract(row: m.Alert) -> Alert:
    return Alert(
        schema_version=SCHEMA_VERSION,
        alert_id=row.alert_id,
        ts=row.ts.timestamp(),
        drone_id=row.drone_id,
        attack_type=row.attack_type,  # type: ignore[arg-type]
        score=float(row.score),
        evidence_msg_ids=list(row.evidence_msg_ids),
        shap_top_features=[(str(name), float(value)) for name, value in row.shap_top_features],
        model_version=row.model_version,
        affected_components=list(row.affected_components),
        status=row.status,  # type: ignore[arg-type]
    )


def alert_out(row: m.Alert) -> AlertOut:
    return AlertOut(
        **alert_contract(row).model_dump(),
        received_at=row.received_at.timestamp(),
        updated_at=row.updated_at.timestamp(),
        updates=row.updates,
    )


def agent_step_row(stream_id: str | None, step: AgentStep) -> dict[str, Any]:
    return {
        "step_id": step.step_id,
        "run_id": step.run_id,
        "seq": step.seq,
        "ts": dt(step.ts),
        "mode": step.mode.value,
        "node": step.node,
        "kind": step.kind.value,
        "summary": step.summary,
        "data": step.data,
        "stream_id": stream_id,
    }


def agent_step_contract(row: m.AgentStepRow) -> AgentStep:
    return AgentStep(
        schema_version=SCHEMA_VERSION,
        step_id=row.step_id,
        run_id=row.run_id,
        seq=row.seq,
        ts=row.ts.timestamp(),
        mode=row.mode,  # type: ignore[arg-type]
        node=row.node,
        kind=row.kind,  # type: ignore[arg-type]
        summary=row.summary,
        data=row.data,
    )


def approval_out(row: m.Approval) -> ApprovalOut:
    return ApprovalOut(
        id=row.id,
        alert_id=row.alert_id,
        action=row.action,  # type: ignore[arg-type]
        target=SenderTarget(**row.target),
        evidence_msg_ids=list(row.evidence_msg_ids),
        status=row.status,  # type: ignore[arg-type]
        requested_by=row.requested_by,
        request_reason=row.request_reason,
        decided_by=row.decided_by,
        reason=row.reason,
        created_at=row.created_at.timestamp(),
        expires_at=row.expires_at.timestamp(),
        decided_at=epoch(row.decided_at),
    )


def block_out(row: m.Block) -> BlockOut:
    return BlockOut(
        id=row.id,
        approval_id=row.approval_id,
        alert_id=row.alert_id,
        match=SenderTarget(**row.match),
        status=row.status,  # type: ignore[arg-type]
        created_at=row.created_at.timestamp(),
        expires_at=row.expires_at.timestamp(),
        renewals=row.renewals,
        ended_at=epoch(row.ended_at),
        ended_by=row.ended_by,
        end_reason=row.end_reason,
    )


def control_out(row: m.ControlEntry) -> ControlOut:
    return ControlOut(
        control_id=row.control_id,
        approval_id=row.approval_id,
        block_id=row.block_id,
        action=row.action,  # type: ignore[arg-type]
        match=SenderTarget(**row.match),
        ts=row.ts.timestamp(),
        expires_at=row.expires_at.timestamp(),
        stream_id=row.stream_id,
        published_at=epoch(row.published_at),
    )


def incident_out(row: m.Incident) -> IncidentOut:
    return IncidentOut(
        id=row.id,
        title=row.title,
        summary=row.summary,
        attack_type=row.attack_type,  # type: ignore[arg-type]
        drone_id=row.drone_id,
        alert_ids=list(row.alert_ids or []),
        notes=row.notes,
        created_by=row.created_by,
        created_at=row.created_at.timestamp(),
        updated_at=row.updated_at.timestamp(),
    )


def report_out(row: m.Report) -> ReportOut:
    return ReportOut(
        id=row.id,
        alert_id=row.alert_id,
        run_id=row.run_id,
        title=row.title,
        format=row.format,
        body=row.body,
        data=row.data,
        created_by=row.created_by,
        created_at=row.created_at.timestamp(),
    )
