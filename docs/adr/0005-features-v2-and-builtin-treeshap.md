# ADR-0005: Window features v2 (write counts) and XGBoost's built-in TreeSHAP

- Status: Accepted (2026-12-04; proposed 2026-12-03, Phase 3c) — confirmed by the project owner
- Context: error analysis of the first full evaluation (features v1, 19 features) showed that the classifier
  confused `command_injection` and `param_tampering` in both directions (88 and 74 of ~640 held-out windows),
  missing requirement M-2 (recall ≥ 0.95) for both. Both attacks are "an unknown sender writes unsigned
  messages"; v1 counts every command-type message together (`unsigned_command_count`, `command_ratio`) and has no
  feature that tells a `PARAM_SET` from a `COMMAND_LONG`. CLAUDE.md's attack → signal table already names
  "param write from unknown endpoint" and "mission upload" as the primary signals of `param_tampering` and
  `mission_tampering`; v1 did not implement them.

  Separately, the `shap` package (0.49) cannot read XGBoost ≥ 3.1 multi-class models (it fails to parse the
  vector `base_score`), and the CPU-only XGBoost 3.1 wheel is the one that avoids a 400 MB CUDA download.

## Decision
1. **Features v2** (`FEATURES_VERSION = 2`, 21 features): add `unknown_param_write_count` (`PARAM_SET`
   messages from a sender whose sys_id or endpoint is not part of the configured system) and
   `unknown_mission_write_count` (`MISSION_COUNT`, `MISSION_ITEM`, `MISSION_ITEM_INT`, `MISSION_CLEAR_ALL` from
   such a sender). Still one implementation in `dronenet_common.features`, used unchanged by the dataset builder
   and the inference service; the bundle records the feature list and version, and the parity test checks both
   sides.

   *Iteration (recorded for honesty):* the first v2 draft counted **all** parameter / mission writes. On the
   calibration split, windows where the legitimate GCS wrote a parameter while a benign monitoring tool (unknown
   port, read-only) was on the link scored like parameter tampering, which pushed the calibrated threshold up
   and cost `param_tampering` recall. Counting writes only from unknown senders is exactly the signal CLAUDE.md
   names ("param write from unknown endpoint") and removes that ambiguity. This was decided from the
   calibration split, but it followed a look at test results, which is recorded here.
2. **SHAP values from XGBoost itself** (`Booster.predict(pred_contribs=True)`): the same exact Tree SHAP
   algorithm (Lundberg et al.) that `shap.TreeExplainer` implements, run inside XGBoost. The `shap` package is
   no longer a dependency. Local accuracy (bias + Σ SHAP = model margin) is tested.

## Consequences
- Models trained on v1 features cannot be served with v2 (the bundle's `features_version` differs); there are
  no deployed v1 models.
- Writes by the *legitimate* GCS do not raise the new counts. An attacker that writes from the real GCS
  endpoint with the real sys_id is not counted either: that case is the documented evasion limitation (T14),
  and MAVLink 2 signing is the real fix.
- One fewer dependency; the SHAP plots are drawn with matplotlib instead of `shap.summary_plot`.
- CLAUDE.md's tech stack listed `shap`; the owner confirmed the swap and the tech stack now names XGBoost's
  built-in TreeSHAP.
