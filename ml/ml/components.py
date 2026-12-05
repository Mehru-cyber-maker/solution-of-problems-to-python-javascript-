"""attack_type -> affected hardware components (docs/drone-anatomy.md §5, ADR-0002).

Most attack types map to a fixed set. Two are refined from the alert's evidence messages:

* ``command_injection``: ``MAV_CMD_DO_MOTOR_TEST`` -> ``cmp_esc``; ``RC_CHANNELS_OVERRIDE`` ->
  ``cmp_rc``; gimbal/mount commands -> ``cmp_payload``; a sender with comp_id 191-194 (onboard
  computer) -> ``cmp_companion``; anything else -> ``cmp_fc``.
* ``telemetry_tampering``: by message type - IMU messages -> ``cmp_imu``, altitude/pressure ->
  ``cmp_baro``, battery -> ``cmp_battery``; all three if the evidence names none of them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Protocol

from dronenet_common import AttackType

COMPONENT_IDS: tuple[str, ...] = (
    "cmp_fc",
    "cmp_gnss",
    "cmp_imu",
    "cmp_mag",
    "cmp_baro",
    "cmp_telemetry",
    "cmp_rc",
    "cmp_esc",
    "cmp_battery",
    "cmp_companion",
    "cmp_payload",
    "cmp_mission",
)

BASE: dict[AttackType, tuple[str, ...]] = {
    AttackType.NORMAL: (),
    AttackType.COMMAND_INJECTION: ("cmp_fc",),
    AttackType.REPLAY: ("cmp_fc", "cmp_telemetry"),
    AttackType.FLOODING: ("cmp_telemetry",),
    AttackType.SPOOFED_SYSID: ("cmp_telemetry", "cmp_companion"),
    AttackType.GPS_TAMPERING: ("cmp_gnss",),
    AttackType.PARAM_TAMPERING: ("cmp_fc", "cmp_mission"),
    AttackType.MISSION_TAMPERING: ("cmp_mission",),
    AttackType.TELEMETRY_TAMPERING: ("cmp_imu", "cmp_baro", "cmp_battery"),
}

MAV_CMD_DO_MOTOR_TEST = 209
GIMBAL_COMMANDS = frozenset({195, 197, 201, 204, 205, 1000, 1001})  # ROI, mount, gimbal manager
GIMBAL_MESSAGES = frozenset(
    {
        "MOUNT_CONTROL",
        "MOUNT_CONFIGURE",
        "GIMBAL_MANAGER_SET_ATTITUDE",
        "GIMBAL_MANAGER_SET_PITCHYAW",
        "GIMBAL_MANAGER_SET_MANUAL_CONTROL",
        "GIMBAL_DEVICE_SET_ATTITUDE",
    }
)
COMPANION_COMP_IDS = frozenset({191, 192, 193, 194})  # MAV_COMP_ID_ONBOARD_COMPUTER{,2,3,4}
IMU_MESSAGES = frozenset(
    {
        "ATTITUDE",
        "ATTITUDE_QUATERNION",
        "HIGHRES_IMU",
        "SCALED_IMU",
        "SCALED_IMU2",
        "RAW_IMU",
    }
)
BARO_MESSAGES = frozenset({"VFR_HUD", "SCALED_PRESSURE", "SCALED_PRESSURE2", "ALTITUDE"})
BATTERY_MESSAGES = frozenset({"BATTERY_STATUS", "SYS_STATUS"})
COMMAND_MESSAGES = frozenset({"COMMAND_LONG", "COMMAND_INT"})


class EvidenceLike(Protocol):
    msg_type: str
    comp_id: int
    payload: dict[str, Any]


def _command_components(evidence: list[EvidenceLike]) -> list[str]:
    found: list[str] = []
    for m in evidence:
        if m.msg_type in COMMAND_MESSAGES:
            cmd = m.payload.get("command")
            if cmd == MAV_CMD_DO_MOTOR_TEST:
                found.append("cmp_esc")
            elif cmd in GIMBAL_COMMANDS:
                found.append("cmp_payload")
        elif m.msg_type == "RC_CHANNELS_OVERRIDE":
            found.append("cmp_rc")
        elif m.msg_type in GIMBAL_MESSAGES:
            found.append("cmp_payload")
        if m.comp_id in COMPANION_COMP_IDS:
            found.append("cmp_companion")
    return found or ["cmp_fc"]


def _telemetry_components(evidence: list[EvidenceLike]) -> list[str]:
    found: list[str] = []
    for m in evidence:
        if m.msg_type in IMU_MESSAGES:
            found.append("cmp_imu")
        elif m.msg_type in BARO_MESSAGES:
            found.append("cmp_baro")
        elif m.msg_type in BATTERY_MESSAGES:
            found.append("cmp_battery")
    return found or list(BASE[AttackType.TELEMETRY_TAMPERING])


def affected_components(
    attack_type: AttackType | str, evidence: Iterable[EvidenceLike] = ()
) -> list[str]:
    """Component IDs for an alert, unique and in catalogue order."""
    atype = AttackType(attack_type)
    ev = list(evidence)
    if atype == AttackType.COMMAND_INJECTION:
        found = _command_components(ev)
    elif atype == AttackType.TELEMETRY_TAMPERING:
        found = _telemetry_components(ev)
    else:
        found = list(BASE[atype])
    wanted = set(found)
    return [c for c in COMPONENT_IDS if c in wanted]
