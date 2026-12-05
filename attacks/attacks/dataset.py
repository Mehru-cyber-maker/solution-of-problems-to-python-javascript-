"""Dataset matrix (for Phase 3c): every attack type x 3 parameter sets x N seeds.

Each generated scenario is a short normal prelude followed by one attack phase. Parameter sets and
seeds vary rate, timing, target drone, attacker endpoint and type-specific options so the traffic is
not trivially separable (FR-13). ``build_scenarios`` is pure and deterministic, and ``dataset_hash``
fingerprints the matrix so a re-run is provably the same experiment (M-16).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from attacks.config import AttackConfig
from attacks.scenarios import Scenario
from dronenet_common import AttackType

# Three parameter sets per attack type. Reserved keys: "rate_hz"/"role" set phase
# fields; everything else is params.
PARAM_SETS: dict[AttackType, list[dict[str, Any]]] = {
    AttackType.COMMAND_INJECTION: [
        {"params": {}},
        {"params": {"message": "rc_override"}},
        {"params": {"command": 209}, "rate_hz": 3.0},  # motor test
    ],
    AttackType.REPLAY: [
        {"params": {}},
        {"params": {"speedup": 10.0}},
        {"params": {"count": 8}},
    ],
    AttackType.FLOODING: [
        {"params": {}, "rate_hz": 80.0},
        {"params": {"message": "param_request_list"}, "rate_hz": 120.0},
        {"params": {}, "rate_hz": 150.0},
    ],
    AttackType.SPOOFED_SYSID: [
        {"params": {}},  # pose as the GCS (255)
        {"params": {"spoof_sys_id": 1}},  # pose as drone 1
        {"params": {}, "rate_hz": 4.0},
    ],
    AttackType.GPS_TAMPERING: [
        {"params": {}},
        {"params": {"drift_deg_per_s": 0.002}},
        {"params": {"drift_deg_per_s": 0.0005}, "rate_hz": 3.0},
    ],
    AttackType.PARAM_TAMPERING: [
        {"params": {"param_id": "NAV_RCL_ACT", "value": 0}},
        {"params": {"param_id": "GF_ACTION", "value": 0}},  # geofence disable
        {"params": {"param_id": "COM_LOW_BAT_ACT", "value": 0}},
    ],
    AttackType.MISSION_TAMPERING: [
        {"params": {"count": 2}},
        {"params": {"count": 4}},
        {"params": {"count": 3}, "rate_hz": 0.3},
    ],
    AttackType.TELEMETRY_TAMPERING: [
        {"params": {"subtype": "imu"}},
        {"params": {"subtype": "alt"}},
        {"params": {"subtype": "battery"}},
    ],
}


def build_scenarios(
    cfg: AttackConfig, seeds: list[int], *, normal_prelude_s: float = 5.0, attack_s: float = 10.0
) -> list[Scenario]:
    """The full matrix as validated Scenario objects (deterministic for given seeds)."""
    scenarios: list[Scenario] = []
    for type_index, (attack_type, param_sets) in enumerate(PARAM_SETS.items()):
        for p_index, preset in enumerate(param_sets):
            for s_index, seed in enumerate(seeds):
                target = 1 + (type_index + p_index + s_index) % max(cfg.drones, 1)
                attacker_sys = 40 + p_index  # 40..42, outside the drone/GCS ids
                attacker_port = 14900 + (type_index * 9 + p_index * 3 + s_index) % 90
                phase: dict[str, Any] = {
                    "attack_type": attack_type.value,
                    "duration_s": attack_s,
                    "target_sys_id": target,
                    "attacker": {"sys_id": attacker_sys, "port": attacker_port},
                    "params": preset.get("params", {}),
                }
                if "rate_hz" in preset:
                    phase["rate_hz"] = preset["rate_hz"]
                if "role" in preset:
                    phase["role"] = preset["role"]
                scenarios.append(
                    Scenario.model_validate(
                        {
                            "scenario_id": f"ds-{attack_type.value}-{p_index}-{seed}",
                            "description": (
                                f"dataset: {attack_type.value} " f"param-set {p_index} seed {seed}"
                            ),
                            "seed": seed,
                            "normal_prelude_s": normal_prelude_s,
                            "phases": [phase],
                        }
                    )
                )
    return scenarios


def dataset_hash(scenarios: list[Scenario]) -> str:
    """A stable fingerprint of the matrix definition (same matrix → same hash, M-16)."""
    payload = json.dumps(
        [s.model_dump(mode="json") for s in scenarios], sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()
