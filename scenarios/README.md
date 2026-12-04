# Scenarios — predefined attack scenario files (Phase 3b)

One YAML file per scenario, run with `python -m attacks run scenarios/<name>.yaml` against the **local PX4
SITL only**. The simulator resolves the target and refuses anything outside `127.0.0.0/8`, `::1` and the
compose subnet, caps packet rate and duration, and always writes the `end` label (also on Ctrl-C).

## Files
Core attack types (one per detector class): `command_injection`, `replay`, `flooding`, `spoofed_sysid`,
`gps_tampering`, `param_tampering`, `mission_tampering`, `telemetry_tampering`.

Component-threat variants from `docs/drone-anatomy.md` §3 — these are **not** separate code paths, they are a
core `attack_type` with specific `params`, so the label's `attack_type` stays correct:
`rc_override`, `motor_test`, `companion_injection`, `gimbal_injection`, `geofence_disable`,
`telemetry_tampering_{imu,alt,battery}`.

## Format
```yaml
scenario_id: command_injection      # ^[a-z0-9][a-z0-9_-]*$ (matches the filename stem)
description: "unsigned COMMAND_LONG from a non-GCS endpoint"
seed: 1                              # fixes the RNG so a run is reproducible
normal_prelude_s: 5                  # seconds of benign traffic before phase 1 (optional; real SITL
                                     # traffic or synthetic, see --prelude in attacks/README.md)
phases:
  - attack_type: command_injection   # any type except 'normal'
    duration_s: 10
    target_sys_id: 1                  # which simulated drone (sys_id)
    attacker: {sys_id: 42, port: 14999}   # source identity + the attacker's own UDP port
    role: as_gcs                      # optional: override the attack's default injection side
    rate_hz: 5                        # optional: packets/s, clamped to ATTACK_MAX_RATE_HZ
    params: {message: command_long}   # optional, type-specific
```
The schema (`attacks/scenarios.py`) rejects unknown keys, `attack_type: normal` in a phase (normal traffic
comes from the normal-flight generator), an empty `phases` list, and out-of-range sys_ids/ports.

## Safety
The web UI never accepts free-form attack parameters; the admin-only "Run demo" button (with `DEMO_MODE=true`)
can only run files listed in the component catalogue. Rate and duration are clamped by `ATTACK_MAX_RATE_HZ`
and `ATTACK_MAX_DURATION_S` regardless of what a file asks for.
