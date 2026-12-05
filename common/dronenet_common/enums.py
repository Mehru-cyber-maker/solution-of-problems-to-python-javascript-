"""Enums shared by every contract.

Values must equal contracts/defs.schema.json (checked by tests).
"""

from enum import StrEnum


class AttackType(StrEnum):
    NORMAL = "normal"
    COMMAND_INJECTION = "command_injection"
    REPLAY = "replay"
    FLOODING = "flooding"
    SPOOFED_SYSID = "spoofed_sysid"
    GPS_TAMPERING = "gps_tampering"
    # Added by ADR-0002.
    PARAM_TAMPERING = "param_tampering"
    MISSION_TAMPERING = "mission_tampering"
    TELEMETRY_TAMPERING = "telemetry_tampering"


class Direction(StrEnum):
    DRONE_TO_GCS = "drone_to_gcs"
    GCS_TO_DRONE = "gcs_to_drone"
    UNKNOWN = "unknown"


class AlertStatus(StrEnum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class LabelPhase(StrEnum):
    START = "start"
    END = "end"


class ControlAction(StrEnum):
    BLOCK_SENDER = "block_sender"
    UNBLOCK_SENDER = "unblock_sender"


class AgentMode(StrEnum):
    INVESTIGATION = "investigation"
    CHAT = "chat"


class AgentStepKind(StrEnum):
    THOUGHT = "thought"
    TOOL_CALL = "tool_call"
    TOOL_RESULT = "tool_result"
    ANALYSIS = "analysis"
    DECISION = "decision"
    APPROVAL_REQUEST = "approval_request"
    GUARDRAIL = "guardrail"
    REPORT = "report"
    ANSWER = "answer"
    ERROR = "error"
    FINAL = "final"


class Severity(StrEnum):
    """MIL-STD-882E hazard severity category."""

    CATASTROPHIC = "I"
    CRITICAL = "II"
    MARGINAL = "III"
    NEGLIGIBLE = "IV"


class Likelihood(StrEnum):
    """MIL-STD-882E probability level, rated assuming unsigned MAVLink."""

    FREQUENT = "A"
    PROBABLE = "B"
    OCCASIONAL = "C"
    REMOTE = "D"
    IMPROBABLE = "E"


class ImpactTag(StrEnum):
    LOSS_OF_CONTROL = "loss_of_control"
    NAVIGATION_INTEGRITY = "navigation_integrity"
    DATALINK = "datalink"
    PAYLOAD_ISR = "payload_isr"
    DATA_EXPOSURE = "data_exposure"
    SAFETY_FAILSAFE = "safety_failsafe"


class MitigationLayer(StrEnum):
    PREVENT = "prevent"
    DETECT = "detect"
    RESPOND = "respond"
    RECOVER = "recover"


# defs.schema.json $defs name -> enum class (used by the parity test).
SCHEMA_ENUMS: dict[str, type[StrEnum]] = {
    "attack_type": AttackType,
    "direction": Direction,
    "alert_status": AlertStatus,
    "label_phase": LabelPhase,
    "control_action": ControlAction,
    "agent_mode": AgentMode,
    "agent_step_kind": AgentStepKind,
    "severity": Severity,
    "likelihood": Likelihood,
    "impact_tag": ImpactTag,
    "mitigation_layer": MitigationLayer,
}
