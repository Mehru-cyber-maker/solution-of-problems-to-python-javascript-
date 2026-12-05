# ADR-0015: Drone Anatomy catalogue, telemetry-physics rule, live component risk and the demo runner

- Status: Accepted (2026-12-05). The project owner approved the Phase 8d plan (all four recommended options):
  physics checks as a fast-path rule with no retrain, a procedural anatomy model, a subprocess demo runner,
  and two stacked PRs. This ADR covers 8d-1 (data, ML, backend; branch `phase-8d-catalogue`). The page itself
  is 8d-2.
- Context: `docs/drone-anatomy.md` specifies the Drone Anatomy page: 12 components, 25 threats (15 simulated,
  10 documented only), detection signals, mitigations, and an admin-only "Run demo". §4 adds three
  cross-sensor consistency signals (altitude, attitude, battery) that the model does not have as features.
  Retraining now would move every cited number in `docs/evaluation.md`. PROMPTS 8d also requires that every
  number on the page comes from `docs/evaluation.md` or the live API.

## Decision
1. **Catalogue.** `common/dronenet_common/components.yaml` is the single source. It is validated at load
   against `contracts/component.schema.json` and the `Component` model, plus cross-entry checks (unique ids
   and threat ids, `mesh_node == id`). The schema gains four optional, backward-compatible fields:
   - component `hardware`;
   - threat `background`;
   - `detection.summary`;
   - mitigation `active` (true only for controls Sentinel itself provides: detect/respond).

   Tests check:
   - parity with the spec's tables (component headings, threat IDs, severity and likelihood);
   - documented-only threats carry no scenario and no command text;
   - every simulated threat's scenario loads within the simulator's rate and duration caps;
   - every listed feature and rule exists.

   The web app gets a generated copy (`web/src/content/components.json`, checked by `check:generated`).
2. **Physics residuals as a fast-path rule, not features (yet).** `dronenet_common.physics` holds three pure
   functions:
   - **`baro_gps_alt_residual`:** VFR_HUD altitude against GLOBAL_POSITION_INT altitude. The smaller distance to
     `alt` (AMSL) or `relative_alt` counts, because autopilots differ on VFR_HUD's reference.
   - **`attitude_rate_residual`:** the roll or pitch change minus the trapezoidal integral of the reported body
     rates.
   - **`battery_discharge_residual`:** the pack voltage change rate beyond a throttle-scaled sag allowance, with
     dt floored at 1 s.

   A third fast-path rule, `telemetry_physics`, compares each drone-sys_id message with the drone's previous
   related one:
   - **Gating:** samples are compared only when ≤ 1 s apart (battery: ≤ 5 s). Replayed frames are skipped,
     because they are replay's business.
   - **Suspect:** of the two messages, the one from an endpoint that is not a configured drone or GCS; otherwise
     the newer one.
   - **Alert type:** a GLOBAL_POSITION_INT suspect gives `gps_tampering`, anything else `telemetry_tampering`.
   - **Evidence:** the suspect endpoint's recent messages. Known endpoints are never block targets, so a
     physics alert on the drone's own endpoint can only lead to `monitor`.
   - **Switch:** admins can turn it off (`detection.rules.telemetry_physics`, migration 0004; `RuleSwitches`
     gets an optional field, default on, so older snapshots stay valid).
   - **Model:** inputs are unchanged, so there is no retrain. In Phase 9 the residuals become model features
     in the same retrain as the other detection fixes.
3. **Feature → component tags.** `FEATURE_COMPONENTS` tags every model feature and residual:
   - link timing, size and sequence features → `cmp_telemetry`;
   - commands → `cmp_fc`;
   - sender identity → both;
   - GPS → `cmp_gnss`;
   - residuals → the sensor they check.

   `shap_by_component` splits each feature's |SHAP| equally across its tags.
4. **Component API** (`/api/components`, `/{id}`, `/{id}/shap`; any signed-in role):
   - **Live risk** = max over the component's active alerts (open, investigating, awaiting_approval) of
     `score × severity weight`. The weights are I 1.0, II 0.75, III 0.5 and IV 0.25. The severity used is the
     highest among the component's threats of the alert's type; II if it lists none. Levels: high ≥ 0.75,
     medium ≥ 0.4, low > 0.
   - **Metrics** come only from the deployed bundle's `ML_MODEL_DIR/evaluation.json`:
     - the decision policy's per-class precision, recall, F1, ROC-AUC and support;
     - the rule baseline's F1;
     - per-type run detection rate and latency;
     - false alarms per hour.

     Missing numbers are `null`; nothing is estimated.
   - **SHAP:** the bundle's global mean |SHAP| per class, grouped by component, with this component's share.
5. **Demo runner** (`POST /api/demo/scenarios/{scenario_id}/run`, plus `GET /api/demo/scenarios` and
   `/api/demo/runs/current`):
   - **Who and when:** admins only, and only with `DEMO_MODE=true`; otherwise every demo route answers 404.
   - **What runs:** scenario IDs are the catalogue's simulated-threat scenario files, and nothing the caller
     sends changes what runs. The body takes a reason only, and unknown fields are rejected. The file must
     resolve inside `<DEMO_REPO_ROOT>/scenarios`.
   - **How it runs:** the backend starts `python -m attacks run <file>` as a child process in its own session.
     The child gets an allow-listed environment (PATH and the like, `ATTACK_*`, `SENSOR_*`, and its own Redis
     URL `DEMO_REDIS_URL`), never the database URL, JWT secret or API keys. The simulator still applies its
     localhost guard and its rate and duration caps.
   - **Limits:** one run at a time (409 otherwise). After `DEMO_TIMEOUT_S` (default 180 s; the simulator caps a
     run at 120 s) the child gets SIGINT, so the kill switch writes `end` labels, then SIGKILL after 10 s.
   - **Audit:** start (`demo.run`, with the reason, threat and component IDs) and finish (`demo.finish`, with
     status, exit code and duration).

## Consequences
- **e2e-quick after the change** (`e2e-20261205T143255Z-5fa5`, not committed, same model):
  - **False alarms:** still 0 in 2 min of normal flight (M-4).
  - **Correct-type p95:**
    - `telemetry_tampering` fell from 115 ms (cited full run) to 1.4 ms;
    - `gps_tampering` fell from 90 ms to 27 ms.
  - **Still failing:** `spoofed_sysid` (1/3 typed correctly) and `replay` p95 (687 ms). Both are the known
    Phase 7 issues in `docs/progress.md`, in parts the new rule does not touch: `spoofed_sysid` uses the GCS
    sys_id, which the physics rule never checks.
- **Metrics are tied to the deployed model.** Until the Phase 9 retrain they describe the model without the
  residual features. The rule's own latency appears in `per_rule` when the evaluation is next regenerated.
- **Compose gap (open, for Phase 10):** the backend image now contains the simulator and the scenarios.
  However, in compose the backend is on the bridge network while the sensor uses host networking, so a demo
  started from the container cannot reach the sensor at `127.0.0.1`. Natively run stacks (`make demo`, the e2e
  local stack) are not affected. Phase 10 decides between a host-network demo override and running the demo
  stack natively. Until then, `DEMO_MODE` stays `false` in compose.
- The three simulated telemetry sub-scenarios (`telemetry_tampering_{imu,alt,battery}.yaml`) each map to one
  component, so the page can demo IMU, barometer and battery separately.

## 8d-2: the page (branch `phase-8d-anatomy`)
- **Model:** `web/scripts/build-anatomy-glb.mjs` builds the drone procedurally from the catalogue, so a part's node
  sits exactly at its camera target. A test keeps the GLB nodes and the catalogue in step.
- **Same rules on both sides:** `web/src/lib/anatomy/model.ts` repeats live risk, metrics and SHAP grouping
  from `backend/app/components.py`, with tests against the same cases, so the mock backend answers like the
  real one. Mock-mode figures are generated from `docs/evaluation.md`.
- **Feature tags** moved from Python into `components.yaml` (`feature_components`), the one source for both.
- **Risk on the page** = the API's value, or the live feed's when an alert arrives before the next API answer,
  so a part glows in the same render as its alert.
- **Mock demo:** the mock backend applies the demo rules (admin, reason, catalogued scenario, one at a time) and
  records a run, but sends no traffic. The page says so.
- **Ghost drone:** for a GPS-tampering alert, the fixes from the evidence endpoints are compared with dead
  reckoning from the drone's own last fix and velocity. Every point comes from recorded messages.
