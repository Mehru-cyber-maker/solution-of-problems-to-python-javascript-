# Scenarios — predefined attack scenario files (Phase 3b)

One YAML file per scenario, run with `python -m attacks run scenarios/<name>.yaml` against the **local PX4 SITL
only**. The simulator resolves the target and refuses anything outside 127.0.0.0/8, ::1 and the compose subnet,
caps packet rate and duration, and always writes the `end` label (also on Ctrl-C).

Planned files (see `PROMPTS.md` Phase 3b and `docs/drone-anatomy.md` §3): `command_injection`, `replay`,
`flooding`, `spoofed_sysid`, `gps_tampering`, `param_tampering`, `mission_tampering`,
`telemetry_tampering_{imu,alt,battery}`, `rc_override`, `motor_test`, `companion_injection`,
`gimbal_injection`, `geofence_disable`.

The web UI never accepts free-form attack parameters; the admin-only "Run demo" button (with `DEMO_MODE=true`)
can only run files listed in the component catalogue.
