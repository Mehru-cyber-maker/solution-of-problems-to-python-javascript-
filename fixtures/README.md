# Fixtures — small recorded traffic used by tests

Tests never need PX4 or the network: they replay files from here. Keep each file small (< 5 MB; CI rejects
bigger files) and add a line to the table below for every file.

| File | Content | Recorded with | Used by |
|---|---|---|---|
| `synthetic_normal_3drones.jsonl` | **synthetic** 20 s normal flight, 3 drones on 50 m circles at 5 m/s, PX4-like rates; GCS heartbeat + one COMMAND_LONG per drone (hard negative). 1,683 lines | `scripts/make_synthetic_fixture.py` (deterministic, seed 7) | `sensor/tests` (decode, features), `common` |
| `sitl_normal_3drones.jsonl` | _to record on the developer machine_: real PX4 SITL flight via `scripts/gcs_fly.py` | `scripts/record_fixture.py --seconds 60` | replaces the synthetic file in feature tests once recorded |

JSONL line format (both scripts): `{"id": "<mav:messages stream id>", "msg": {<mav:messages entry>}}`.

Formats: `.tlog` (MAVLink telemetry log), `.pcap` (UDP capture), `.jsonl` (one `mav:messages` entry per line).
Never commit captures that contain anything other than local SITL traffic.
