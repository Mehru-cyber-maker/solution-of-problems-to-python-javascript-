# Fixtures — small recorded traffic used by tests

Tests never need PX4 or the network: they replay files from here. Keep each file small (< 5 MB; CI rejects
bigger files) and add a line to the table below for every file.

| File | Content | Recorded with | Used by |
|---|---|---|---|
| _(none yet — first recordings in Phase 3a with `scripts/record_fixture.py`)_ | | | |

Formats: `.tlog` (MAVLink telemetry log), `.pcap` (UDP capture), `.jsonl` (one `mav:messages` entry per line).
Never commit captures that contain anything other than local SITL traffic.
