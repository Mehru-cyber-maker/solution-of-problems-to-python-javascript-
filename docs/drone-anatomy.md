# Drone Anatomy & Attack Surface — Feature Spec

A dashboard tab that shows a 3D quadcopter. Zooming in reveals its hardware components; selecting one shows what
it does, how it can be attacked, how DroneNet Sentinel **demonstrates** the attack in the simulator, how the ML
pipeline **detects** it, and how to **mitigate** it. Live alerts light up the affected component.

This document is the source for `common/dronenet_common/components.yaml` (the component catalogue) — build the
YAML from it in Phase 8d and keep them in sync.

---

## 1. Ground rules (safety and scope)

| Rule | Why |
|---|---|
| Only threats delivered as **MAVLink messages** are simulated, and only against local PX4 SITL via the attack CLI (localhost guard applies). | The project is 100% software; MAVLink-level attacks are reproducible and legal in a simulator. |
| RF, hardware and firmware threats (GNSS spoofing/jamming over the air, RC jamming, acoustic injection into MEMS sensors, ESC/bootloader implants) are **`documented_only`**: the UI shows background, detection ideas and mitigations, and a "Not simulated" badge — never a demo, never commands, never tooling. | Transmitting on GNSS/RC bands is illegal in most countries; hardware attacks are outside a software project. |
| The UI never accepts free-form attack parameters. The optional "Run demo" button runs a **predefined scenario file** only, is admin-only, and only exists when `DEMO_MODE=true`. | The dashboard must not become an attack console. |
| Every threat cites its source: MAVLink message IDs, PX4 parameter names, or a published paper/standard. | Viva-proof and accurate. |

---

## 2. Threat rating (defence-engineering style)

Each threat gets a **hazard severity** and **likelihood** using MIL-STD-882E categories, combined into a Risk
Assessment Code shown as a coloured chip.

| Severity | Meaning for a drone |
|---|---|
| **I — Catastrophic** | loss of vehicle in flight, or vehicle redirected to an unintended location |
| **II — Critical** | loss of navigation integrity or datalink; mission aborted; operator acts on false data |
| **III — Marginal** | payload/ISR degraded, mission quality reduced |
| **IV — Negligible** | information exposure with no direct safety effect |

| Likelihood (in this system, before mitigations) | |
|---|---|
| A Frequent · B Probable · C Occasional · D Remote · E Improbable | rated assuming **unsigned MAVLink**, which is the PX4 default |

Mission-impact tags (filterable in the UI): `loss_of_control`, `navigation_integrity`, `datalink`, `payload_isr`,
`data_exposure`, `safety_failsafe`.

Defence-in-depth layer shown per mitigation: **Prevent** (signing, encryption, hardening) → **Detect** (Sentinel
rules + ML) → **Respond** (agent + human approval) → **Recover** (PX4 failsafes).

---

## 3. Component catalogue

Notation: message names with IDs, e.g. `COMMAND_LONG (76)`. "Demo" is the local simulator command.
`attack_type` uses the attack-type enum in CLAUDE.md (extended by ADR-0002, see §6).

### 3.1 Flight controller (autopilot) — `cmp_fc`
**Role:** runs PX4: state estimator (EKF2), attitude/position controllers, commander (arming, modes, failsafes)
and the MAVLink stack. Every command ends here.
**MAVLink out:** `HEARTBEAT (0)`, `SYS_STATUS (1)`, `ATTITUDE (30)`, `AUTOPILOT_VERSION (148)` · **in:** `COMMAND_LONG (76)`, `SET_MODE (11)`, `PARAM_SET (23)`, mission protocol.

| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection (features → model) | Mitigation |
|---|---|---|---|---|---|---|---|
| T-FC-01 | Unauthenticated command injection: force-disarm or mode change from an unknown sender | I / B | `command_injection` | yes | `python -m attacks run scenarios/command_injection.yaml` → `COMMAND_LONG (76)` with `MAV_CMD_COMPONENT_ARM_DISARM (400)`, param2 = 21196 (force), from sys_id 42 | `unknown_sys_id_count`, `unsigned_command_count`, `command_ratio`, `endpoints_per_sysid` → fast-path rule + XGBoost | MAVLink 2 signing; proxy allow-list of GCS endpoints; Sentinel block after approval |
| T-FC-02 | Replay of previously valid commands | II / B | `replay` | yes | `scenarios/replay.yaml` (captured frames re-sent at original and 10× timing) | `seq_repeats`, `duplicate_payload_hash_count`, `time_boot_ms` regression → rule + XGBoost | signing with timestamps (replay window); sequence checks |
| T-FC-03 | Parameter tampering: disable failsafes (`NAV_DLL_ACT`, `NAV_RCL_ACT`, `COM_LOW_BAT_ACT`, `GF_ACTION` → 0) | I / C | `param_tampering` | yes | `scenarios/param_tampering.yaml` → `PARAM_SET (23)` from a non-GCS endpoint | safety-critical param written by unknown endpoint or while airborne → rule; `unknown_param_write_count` → XGBoost (features v2, ADR-0005); change log diff | signing; param write allow-list; read-back audit after flight |
| T-FC-04 | Malicious firmware / bootloader implant | I / E | — | **documented_only** | — | firmware hash/version change in `AUTOPILOT_VERSION (148)` vs. approved baseline | signed firmware, secure boot, supply-chain control |

### 3.2 GNSS receiver & GPS mast — `cmp_gnss`
**Role:** absolute position and time for navigation and geofencing.
**MAVLink out (via FC):** `GPS_RAW_INT (24)`, `GLOBAL_POSITION_INT (33)`.

| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-GNSS-01 | Position telemetry tampering: false lat/lon/alt delivered to the GCS | II / B | `gps_tampering` | yes | `scenarios/gps_tampering.yaml` → altered `GLOBAL_POSITION_INT (33)` / `GPS_RAW_INT (24)` values in the link | implied speed/acceleration beyond airframe limits; GPS vs. velocity/IMU dead-reckoning residual; `eph`/`satellites_visible` jumps → physics rule + XGBoost | signing; cross-check with inertial estimate; "ghost drone" view for the operator |
| T-GNSS-02 | Over-the-air GNSS spoofing | II / C | — | **documented_only** | — | GPS-vs-INS innovation (`ESTIMATOR_STATUS (230)`), position/clock drift, unusually uniform signal strength | multi-constellation, Galileo OSNMA authentication, controlled-reception-pattern antennas, INS fallback |
| T-GNSS-03 | Over-the-air GNSS jamming | II / C | — | **documented_only** | — | `fix_type` drop, `eph` growth, satellites lost, receiver jamming indicators where reported | anti-jam antenna, INS/visual-odometry fallback, failsafe to hold/land |

### 3.3 IMU (accelerometer + gyroscope) — `cmp_imu`
**Role:** high-rate motion sensing for attitude control. **MAVLink out:** `HIGHRES_IMU (105)`, `RAW_IMU (27)`.

| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-IMU-01 | IMU telemetry tampering (operator sees false motion) | III / C | `telemetry_tampering` | yes | `scenarios/telemetry_tampering_imu.yaml` | `ATTITUDE (30)` vs. integrated gyro consistency → rule | signing |
| T-IMU-02 | Acoustic/resonance injection into MEMS sensors (Son et al., USENIX Security 2015) | I / E | — | **documented_only** | — | vibration metrics, IMU disagreement between redundant sensors | mechanical damping, sensor redundancy and voting |

### 3.4 Magnetometer (compass) — `cmp_mag`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Detection | Mitigation |
|---|---|---|---|---|---|---|
| T-MAG-01 | Magnetic interference / heading corruption | II / D | — | **documented_only** | heading vs. GPS course-over-ground disagreement; EKF2 innovation checks | multiple compasses, GPS-heading fallback |

### 3.5 Barometer — `cmp_baro`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-BARO-01 | Altitude telemetry tampering | II / C | `telemetry_tampering` | yes | `scenarios/telemetry_tampering_alt.yaml` → altered `VFR_HUD (74)` / `GLOBAL_POSITION_INT (33)` altitude | baro alt vs. GPS alt vs. climb-rate consistency | signing; sensor cross-checks |

### 3.6 Telemetry radio / datalink — `cmp_telemetry`
**Role:** MAVLink link to the GCS (SiK 433/915 MHz radio on real drones; UDP in SITL).

| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-TEL-01 | Flooding / link DoS → datalink-loss failsafe | II / B | `flooding` | yes | `scenarios/flooding.yaml` → high-rate `HEARTBEAT (0)` / `PARAM_REQUEST_LIST (21)` | `msg_rate`, inter-arrival mean/std collapse, size entropy → rule + Isolation Forest + XGBoost | rate limiting in proxy; `NAV_DLL_ACT` failsafe set to RTL |
| T-TEL-02 | GCS impersonation (attacker uses sys_id 255) | I / B | `spoofed_sysid` | yes | `scenarios/spoofed_sysid.yaml` | same sys_id from two endpoints; per-(sys_id, endpoint) seq discontinuity | signing; endpoint pinning |
| T-TEL-03 | Eavesdropping on unencrypted telemetry | IV / A | — | **documented_only** | — | not detectable passively | link encryption. **Note:** MAVLink 2 signing authenticates messages but does **not** encrypt them |

### 3.7 RC receiver — `cmp_rc`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-RC-01 | RC override injection over MAVLink (`RC_CHANNELS_OVERRIDE (70)`) | I / C | `command_injection` | yes | `scenarios/rc_override.yaml` | override messages from a non-GCS endpoint; stick inputs inconsistent with mode → rule | signing; disable MAVLink RC override when not needed |
| T-RC-02 | Over-the-air RC jamming / link takeover | II / C | — | **documented_only** | — | `RC_CHANNELS (65)` RSSI drop, RC-loss events | `NAV_RCL_ACT` failsafe, frequency-hopping RC links |

### 3.8 ESCs & motors — `cmp_esc`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-ESC-01 | Motor-test / disarm command while airborne | I / C | `command_injection` | yes | `scenarios/motor_test.yaml` → `COMMAND_LONG (76)` with `MAV_CMD_DO_MOTOR_TEST (209)` | actuator command while armed and airborne (flight-phase rule); `SERVO_OUTPUT_RAW (36)` anomaly | signing; PX4 rejects motor test when armed — show this as a defence |
| T-ESC-02 | ESC firmware tampering | I / E | — | **documented_only** | — | motor response vs. commanded output residual | signed ESC firmware, supply-chain control |

### 3.9 Battery & power module — `cmp_battery`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-BAT-01 | False battery telemetry (`BATTERY_STATUS (147)`, `SYS_STATUS (1)`): fake "low" aborts the mission; fake "full" hides a real problem | II / C | `telemetry_tampering` | yes | `scenarios/telemetry_tampering_battery.yaml` | voltage/current physics: discharge rate vs. throttle, impossible jumps → rule + XGBoost | signing; onboard failsafe uses local sensors, not GCS data |

### 3.10 Companion computer — `cmp_companion`
**Role:** Raspberry Pi / Jetson running a MAVLink router, vision or autonomy software (component ID 191, `MAV_COMP_ID_ONBOARD_COMPUTER`).

| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-CC-01 | Compromised companion sends commands using the drone's real sys_id (insider path) | I / C | `command_injection` | yes | `scenarios/companion_injection.yaml` (comp_id 191 sends arm/mode commands) | per-component fingerprint: comp 191 normally never sends arming commands → rule + per-drone fingerprint model | least-privilege routing, per-component signing keys, host hardening |
| T-CC-02 | Telemetry/video exfiltration from a compromised host | IV / C | — | **documented_only** | — | unexpected outbound flows (network monitoring) | egress filtering, disk encryption |

### 3.11 Camera & gimbal — `cmp_payload`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-PAY-01 | Gimbal/camera command injection (`MAV_CMD_DO_GIMBAL_MANAGER_PITCHYAW (1000)`) points the sensor away from the target | III / C | `command_injection` | yes | `scenarios/gimbal_injection.yaml` | payload commands from an unknown endpoint → rule | signing; gimbal manager control ownership |
| T-PAY-02 | Video link interception or hijack | III / C | — | **documented_only** | — | — | encrypted video link |

### 3.12 Mission & geofence (logical, in FC memory) — `cmp_mission`
| ID | Threat | Sev/Lik | attack_type | Simulated? | Demo | Detection | Mitigation |
|---|---|---|---|---|---|---|---|
| T-MIS-01 | Waypoint tampering: mission re-uploaded mid-flight (`MISSION_COUNT (44)` + `MISSION_ITEM_INT (73)`) | I / C | `mission_tampering` | yes | `scenarios/mission_tampering.yaml` | mission upload while airborne from a non-GCS endpoint; diff vs. approved mission hash → rule; `unknown_mission_write_count` → XGBoost (features v2, ADR-0005) | signing; mission lock in flight; approved-mission hash check |
| T-MIS-02 | Geofence disabled via `PARAM_SET (23)` on `GF_ACTION` | I / C | `param_tampering` | yes | `scenarios/geofence_disable.yaml` | see T-FC-03 | see T-FC-03 |

---

## 4. Machine learning in this tab

| What | How |
|---|---|
| **Component risk score (live)** | For each component: max over open alerts whose `attack_type` maps to it (§5), weighted by alert score and severity. Shown as a gauge and as the glow intensity on the 3D part. |
| **Feature → component attribution** | Every feature in `common/` declares the component(s) it observes (e.g. `implied_speed` → `cmp_gnss`). Per-alert SHAP values are summed per component, so the panel can say "71% of this alert's evidence came from GNSS features". |
| **Global importance per component** | Bar chart of mean |SHAP| per feature, grouped by component, from the current model in MLflow. |
| **Physics-consistency models** | Small, explainable checks per sensor: GPS vs. inertial dead-reckoning residual, baro vs. GPS altitude, battery discharge vs. throttle. Each outputs a residual used as an ML feature and as a fast-path rule. |
| **Per-drone / per-component fingerprint** | Baseline message mix and rates per `(sys_id, comp_id)`; Isolation Forest flags deviations (catches T-CC-01 and spoofing). |
| **Per-threat metrics** | For each simulated threat: precision, recall, F1, detection latency p95, from `docs/evaluation.md` — shown in the Detection tab so every claim on screen is backed by an evaluation number. |

---

## 5. attack_type → component mapping

| attack_type | Components |
|---|---|
| `command_injection` | `cmp_fc`, `cmp_esc`, `cmp_rc`, `cmp_payload`, `cmp_companion` (by command / comp_id) |
| `replay` | `cmp_fc`, `cmp_telemetry` |
| `flooding` | `cmp_telemetry` |
| `spoofed_sysid` | `cmp_telemetry`, `cmp_companion` |
| `gps_tampering` | `cmp_gnss` |
| `param_tampering` | `cmp_fc`, `cmp_mission` |
| `mission_tampering` | `cmp_mission` |
| `telemetry_tampering` | `cmp_imu`, `cmp_baro`, `cmp_battery` (by message type) |

For `command_injection`, the exact component comes from the evidence: `MAV_CMD_DO_MOTOR_TEST` → `cmp_esc`,
`RC_CHANNELS_OVERRIDE` → `cmp_rc`, gimbal commands → `cmp_payload`, comp_id 191 sender → `cmp_companion`, else `cmp_fc`.

---

## 6. Contract changes (approved 2026-11-30, ADR-0002)

1. Extend the attack-type enum with `param_tampering`, `mission_tampering`, `telemetry_tampering`. This touches
   attacks/, ml/ (new classes, more data), backend, web and the agent prompt — schedule it as part of Phase 3b/3c
   if approved, otherwise keep these threats `documented_only`.
2. Add `affected_components: ["cmp_gnss"]` to the `mav:alerts` entry (derived by the inference service using §5).
3. New contract `contracts/component.schema.json` (catalogue entries) — see CLAUDE.md.

---

## 7. UI and interaction design

**Zoom levels**
| Level | Camera | What is shown |
|---|---|---|
| L0 Overview | whole drone, slow idle rotation | opaque shell; pulsing hotspot pins on each component; live risk glow |
| L1 X-ray (scroll/pinch in past a threshold) | closer | shell fades to ~15% opacity, internal parts appear with labels; optional animated MAVLink data-flow lines (GNSS → FC → telemetry radio → GCS) |
| L2 Focus (click a part or a pin) | GSAP camera fly-to the part's preset | selected part highlighted, others dimmed; side panel opens |

**Side panel tabs for the selected component**
1. **Overview:** role, typical hardware, MAVLink messages in/out, related PX4 parameters.
2. **Threats:** list with severity chips (MIL-STD-882E), likelihood, mission-impact tags, `Simulated` / `Not simulated` badge.
3. **Attack demo:** the scenario command (copy button), the MAVLink messages the scenario sends, an animated timeline of the attack, and (admin + `DEMO_MODE` only) a "Run demo" button for the predefined scenario. Documented-only threats show background and references instead.
4. **Detection:** features used, the rule and the model, SHAP importance for this component, per-threat metrics, live risk gauge, recent alerts (click → Alerts + Agent panel).
5. **Mitigation:** controls grouped by Prevent / Detect / Respond / Recover; which ones are active in this deployment.

**Other details**
- "Exploded view" slider reuses the Landing page animation.
- "Ghost drone" overlay for `gps_tampering`: reported path (red) vs. inertial estimate (cyan).
- Alerts page and agent reports link to `/anatomy?component=cmp_gnss&threat=T-GNSS-01`.
- Optional banner style: "UNCLASSIFIED // TRAINING SIMULATION".
- 2D fallback: SVG schematic with the same hotspots and panel.
- Keyboard: Tab cycles components, Enter focuses, Esc zooms out. Reduced motion: instant camera cuts.

**3D asset**
- Low-poly quadcopter GLB (< 1.5 MB, Draco/meshopt), one named node per component (`cmp_fc`, `cmp_gnss`, …) plus
  `shell`; camera presets stored in the catalogue (`camera: {position, target}`).
- Use a CC0/CC-BY model (record the licence in `web/public/models/LICENSE.md`) or model it in Blender.

---

## 8. API

| Method | Path | Role | Notes |
|---|---|---|---|
| GET | `/api/components` | analyst | catalogue + live risk per component |
| GET | `/api/components/{id}` | analyst | full entry, recent alerts, per-threat metrics |
| GET | `/api/components/{id}/shap` | analyst | SHAP importance grouped for this component |
| POST | `/api/demo/scenarios/{scenario_id}/run` | admin | only if `DEMO_MODE=true`; only scenario files listed in the catalogue; localhost guard still applies; audited |

The agent can cite a component in reports (e.g. "affected component: GNSS receiver (T-GNSS-01)"); adding a
`get_component_info` tool is optional and needs approval, since the CLAUDE.md tool list is fixed.

---

## 9. Acceptance criteria
- Every component node in the GLB has a catalogue entry and vice versa (test).
- Every simulated threat has a scenario file that exists and passes the localhost guard (test).
- No `documented_only` threat exposes a command or a run button (test).
- Running `scenarios/gps_tampering.yaml` makes `cmp_gnss` glow within 1 s of the alert, and the panel shows the alert.
- 60 fps at L0/L1 on a mid-range laptop; L1 transition < 400 ms; 2D fallback works with WebGL off.
- Lighthouse accessibility ≥ 90 on `/anatomy`.

## 10. References
MAVLink common message set (message and command IDs above) · PX4 parameter reference (failsafe and geofence
parameters) · MIL-STD-882E (system safety, hazard severity/probability) · RTCA DO-326A / EUROCAE ED-202A
(airworthiness security) · NIST SP 800-82 (OT/ICS security) · MITRE ATT&CK for ICS · Son et al., "Rocking Drones
with Intentional Sound Noise on Gyroscopic Sensors", USENIX Security 2015 · Galileo OSNMA (navigation message
authentication).
