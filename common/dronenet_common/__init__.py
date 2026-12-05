"""DroneNet Sentinel shared package: data contracts, schema validation, stream helpers.

Feature extraction (single implementation for sensor, training and inference)
is added in Phase 3a/3c.
"""

from dronenet_common.enums import (
    AgentMode,
    AgentStepKind,
    AlertStatus,
    AttackType,
    ControlAction,
    Direction,
    ImpactTag,
    LabelPhase,
    Likelihood,
    MitigationLayer,
    Severity,
)
from dronenet_common.models import (
    CONTRACT_MODELS,
    SCHEMA_VERSION,
    AgentStep,
    Alert,
    Attacker,
    AttackThresholds,
    Component,
    Contract,
    Control,
    DetectionSettings,
    Label,
    MavMessage,
    RuleSwitches,
    SenderMatch,
    Threat,
    WsFrame,
    WsMessage,
)

__version__ = "0.1.0"

__all__ = [
    "CONTRACT_MODELS",
    "SCHEMA_VERSION",
    "AgentMode",
    "AgentStep",
    "AgentStepKind",
    "Alert",
    "AlertStatus",
    "AttackThresholds",
    "AttackType",
    "Attacker",
    "Component",
    "Contract",
    "Control",
    "ControlAction",
    "DetectionSettings",
    "Direction",
    "ImpactTag",
    "Label",
    "LabelPhase",
    "Likelihood",
    "MavMessage",
    "MitigationLayer",
    "RuleSwitches",
    "SenderMatch",
    "Severity",
    "Threat",
    "WsFrame",
    "WsMessage",
]
