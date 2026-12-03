# ADR-0002: Extend the attack-type enum and add affected components to alerts

- Status: Accepted (2026-11-30)
- Context: The Drone Anatomy feature (`docs/drone-anatomy.md`) maps threats to hardware components. Five threats
  (failsafe/geofence parameter changes, mid-flight mission changes, false IMU/altitude/battery telemetry) are
  MAVLink-level, can be simulated safely in local SITL, and do not fit the original five attack types.

## Decision
1. Add three attack types: `param_tampering`, `mission_tampering`, `telemetry_tampering`.
   Full enum: `normal, command_injection, replay, flooding, spoofed_sysid, gps_tampering, param_tampering,
   mission_tampering, telemetry_tampering`.
2. Add `affected_components: list[str]` to `mav:alerts`, derived by the inference service from the mapping in
   `docs/drone-anatomy.md` §5.
3. Add the component catalogue contract `contracts/component.schema.json`.

## Consequences
- attacks/: six more scenario files (param_tampering, geofence_disable, mission_tampering, telemetry_tampering_imu,
  telemetry_tampering_alt, telemetry_tampering_battery), all under the localhost guard.
- ml/: three more classes; more data per class needed; new features (safety-critical param writes, mission upload
  while airborne, cross-sensor consistency residuals); evaluation tables grow to 8 attack classes.
- backend, web, agent prompt and contract tests must include the new values.
- Since the contracts are created in Phase 1, this lands in `schema_version: 1` with no migration.
