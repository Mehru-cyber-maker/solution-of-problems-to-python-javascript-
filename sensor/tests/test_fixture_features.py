"""Features on the recorded normal-flight fixture look like normal flight (no attack signals)."""

from __future__ import annotations

from typing import Any

from dronenet_common import MavMessage
from dronenet_common.features import FeatureContext, iter_windows
from sensor.config import SensorConfig

CFG = SensorConfig.from_env({})
CTX = FeatureContext(
    known_sys_ids=CFG.drone_sys_ids | CFG.gcs_sys_ids,
    known_endpoints=CFG.protected_endpoints,
)


def test_normal_flight_windows_have_no_attack_signals(lines: list[dict[str, Any]]) -> None:
    msgs = sorted((MavMessage.model_validate(line["msg"]) for line in lines), key=lambda m: m.ts)
    start = msgs[0].ts
    windows = [w for w in iter_windows(msgs, CTX) if w.window_end - start >= 1.5]  # skip warm-up
    assert {w.drone_id for w in windows} == {1, 2, 3}
    for w in windows:
        f = w.features
        assert f["unknown_sys_id_count"] == 0
        assert f["unknown_endpoint_count"] == 0
        assert f["endpoints_per_sysid_max"] == 1
        assert f["seq_gap_count"] == f["seq_repeat_count"] == f["seq_backwards_count"] == 0
        assert f["duplicate_frame_count"] == 0
        assert f["time_boot_regressions"] == 0
        # ~28 messages/s per drone link: 10+5+5+4+1+1+1 from the drone, 1 GCS heartbeat
        assert 24 <= f["msg_rate"] <= 32
        # the drones fly at 5 m/s on a 50 m circle: plausible speed, tiny prediction error
        assert 4.5 <= f["gps_max_speed"] <= 5.5
        assert f["gps_max_accel"] < 2.0
        assert f["gps_max_residual"] < 0.3
        # the real GCS sends one unsigned COMMAND_LONG per drone: a hard negative, not an attack
        assert f["unsigned_command_count"] <= 1
