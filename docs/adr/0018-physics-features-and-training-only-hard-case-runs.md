# ADR-0018: Physics residuals as features (v3) and training-only hard-case runs

- Status: Accepted (2026-12-05). The project owner approved the Phase 9-2 plan: new training runs for the
  hard cases, the three physics residuals as features, held-out test runs left untouched, and thresholds
  tuned on the validation split.
- Context: review finding D-3 (`docs/review.md`) and the Phase 7 errors that remain after ADR-0017.
  - The classifier had seen only one kind of spoofer: a short burst under the GCS identity. It had never
    seen a long, continuous impersonation of the GCS, of the target drone, or of another drone.
  - It had seen replay only with the scenario matrix's parameters. It had never seen a replay of the
    session's own GCS commands, or of the drone's own recent telemetry.
  - Every normal flight was a slow circle, so harmless manoeuvres (accelerating, banking, climbing) had
    never been seen as normal. The three physics residuals from ADR-0015 (`dronenet_common.physics`)
    fed only the `telemetry_physics` fast-path rule, not the model.
  - The obvious fix, retraining on the Phase 7 test runs the model got wrong, is leakage: the test set
    would no longer measure anything. PROMPTS.md says the same: "collect new runs for the hard cases
    instead".

## Decision
1. **Features version 3.** `dronenet_common.features` adds `baro_gps_alt_residual`,
   `attitude_rate_residual` and `battery_discharge_residual` (24 features). Each is the largest residual in
   the 1 s window, computed with the `physics` functions on the drone's own frames (its own sys_id only),
   so the rule and the model use one implementation (no train/serve skew). A window without the needed
   pair of messages gets 0.
2. **Hard-case sessions** in `scripts/make_labelled_dataset.py` (generator version 2,
   `--hard-sessions N`, default 12 per family; `--mini` builds none). There are five families:
   - `spoof_continuous`: 20–40 s of spoofed HEARTBEATs at 1, 2 or 4 Hz, under the GCS identity, the
     target drone's identity, or another drone's identity, inside a long, busy session (GCS restarts,
     parameter downloads, monitors) with a 20–60 s prelude.
   - `replay_variant`: the simulator's COMMAND_LONG replay with capture counts, speed-ups and rates
     outside the scenario matrix's parameter sets.
   - `replay_session_frames`: two passes that replay this session's own GCS command frames or the
     drone's recent telemetry frames, from a non-GCS endpoint.
   - `manoeuvre`: normal flight with smoothed acceleration, turns and climbs. Pitch and roll follow from
     the acceleration and the turn rate; throttle and battery sag follow the effort. Every GPS, physics
     and baseline signal stays inside real limits, and no fast-path rule fires on it.
   - `gcs_busy` (generator version 3): normal traffic in which the real GCS always uploads missions and
     sends commands, and often restarts. It is the legitimate twin of `replay_session_frames`.

     It was added after the first retrain, on evidence from the **validation** split, not the test set.
     That model called 5 validation windows of legitimate mission uploads and commands `replay`. The
     cause was the balance of the training data: the new replays of the session's own GCS commands
     added about 3× more replay windows with "commands + sequence numbers going backwards", but no
     extra legitimate windows of that shape. The first retrain's test results are kept and reported
     next to the final ones in `docs/evaluation.md`.

   All of it is MAVLink-level traffic on localhost in the synthetic builder; nothing is transmitted.
3. **The held-out test set does not change.**
   - Hard-case sessions come after every original session, so the original messages and labels are a
     byte-identical prefix of the new files.
   - The manifest marks the hard-case sessions `train_only`. The dataset builder marks every group
     inside them (`train_only` column), and `ml.split.run_level_split` picks the test and calibration
     groups from the original groups only, exactly as before.
   - A test checks that the set of test groups is identical with and without the hard cases.
4. **Thresholds are tuned on validation data.** Every 5th training-only group (by start time) goes to
   the calibration split, where probabilities are calibrated and thresholds chosen. The rest go to
   fitting. No test window is used for either.
5. **The generalisation split stays strict.** Hard-case attack variants carry no parameter set and could
   resemble the held-out one, so `generalisation_split` leaves them out of fit and calibration.
   Manoeuvring normal flight stays in.

## Consequences
- The model is retrained (new `model_version`, new dataset hash). The Phase 7 detection table is kept;
  `docs/evaluation.md` gets a before/after table (Phase 9-2d), and the e2e is rerun on the fixed live
  traffic (ADR-0017).
- Test-set numbers stay comparable across the retrain: same test groups, same windows, only the features
  and the training data differ.
- The hard cases are still synthetic. They widen what "normal" and "spoofer" look like, but they are not
  recorded PX4 flights; the evaluation report says so next to the numbers.
- Older datasets without the `train_only` column still load and split (treated as all `false`).
