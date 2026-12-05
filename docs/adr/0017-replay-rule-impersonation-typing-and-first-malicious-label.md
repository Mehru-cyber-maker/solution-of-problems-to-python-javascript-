# ADR-0017: Replay fast-path rule, HEARTBEAT impersonation typing, `first_malicious_ts`, and the live-traffic fix

- Status: Accepted (2026-12-05). The project owner approved the Phase 9-2 plan: a fast-path rule for replay
  *and* a second label point, so both latencies are reported. (ADR-0016, the flood response policy, is the
  other Phase 9-2 decision.)
- Context: review findings D-1 and D-2 (`docs/review.md`), from the Phase 7 run `e2e-20261204T194438Z-67fc`:
  - `spoofed_sysid` was typed correctly in 3 of 20 runs;
  - `replay` reached the correct type at p95 584 ms, against a 500 ms target.

  The recorded run (its Redis AOF was kept) shows three separate causes:
  1. **The e2e harness's legitimate traffic was not PX4-like.** `attacks.normal.normal_flight` encoded
     every HEARTBEAT, then every ATTITUDE, and so on, then sorted by time. The drone's sequence numbers
     therefore jumped back and forth: about 12 gaps and 15 backward steps per 1 s window, against about 0
     in the training data. Its GPS velocity was a fixed 5 m/s north on a circular path: 0.85 m residual per
     fix, against 0.02 m.

     Scoring the recorded spoofer windows with the deployed model:
     - as recorded: 41/41 typed `telemetry_tampering`;
     - with the sequence counts of a single-counter sender: 41/41 `spoofed_sysid`.

     The skew was in the test traffic, not in the detector.
  2. **Rule (b)'s first guess.** A HEARTBEAT's payload is constant. A spoofer's fresh HEARTBEAT under the
     GCS identity is byte-identical to an old legitimate one whenever the two sequence numbers coincide,
     and `_impersonation_type` read that as `replay`.
  3. **Replay timing.** No rule types a replayed command. The scenario sends 5 or 8 fresh "captured"
     frames and repeats them only after 0.5 s or 0.8 s. Until the first repeat, nothing tells the frames
     from new commands, yet latency was measured from the label start.

## Decision
1. **Fix the generator, not the model, for cause 1.** `normal_flight` plans every message, then encodes
   them in send order with one encoder per sender, so each sender's sequence number goes up by one per
   frame. The reported GPS velocity is the derivative of the flown path.

   Tests check both properties and fail on the old generator. Every window feature of the fixed live
   traffic now lies inside the training data's range for normal flight.
2. **A repeated HEARTBEAT is never replay evidence** (`rules.CONSTANT_PAYLOAD`). A pure-HEARTBEAT
   impersonation falls through to `spoofed_sysid`.
3. **Fast-path rule (d) `replayed_command`.** It fires on a command-type frame (`COMMAND_TYPES`) that is
   byte-identical to one already seen on the same link within `frame_memory_s` (30 s), sent from an
   endpoint that is not a configured drone or GCS. It is typed `replay` at the first repeat. Signed frames
   count too: the proxy does not verify signatures, and a replayed signed frame is still a replay.

   A legitimate retry is not affected: it carries a new sequence number, so its bytes differ, and it comes
   from a known endpoint. The evidence cites the original frame first, then the repeats. The approval
   endpoint never targets a known endpoint, so citing the GCS's original cannot block the GCS.

   The rule has its own switch, `detection.rules.replayed_command` (on). It is wired like ADR-0015's
   `telemetry_physics`: optional in `RuleSwitches` and the `detection_settings` contract, seeded by
   migration 0005.
4. **Label point `first_malicious_ts`.** This is an optional field on `start` labels. It holds the planned
   send time of the first frame that carries the attack's signal: the start label's time plus the offset
   from `attacks.generators.first_malicious_offset`.
   - For replay, that frame is the first repeated frame; for every other attack, it is the first frame.
   - The field is left out when unset, so existing labels, fixtures and the dataset's label file stay
     byte-identical. `schema_version` stays 1: the field is an addition that older entries satisfy.
   - The e2e harness reports both measures. *Correct p95* runs from the label start, as NFR-1 defines it.
     *From signal p95* runs from `first_malicious_ts`.
   - The NFR-1 criterion row is still judged from the label start, and a second row reports the "from
     signal" figure. Neither replaces the other.

## Consequences
- The Phase 7 detection table was measured on skewed live traffic. Phase 9-2 reruns the full e2e, and
  `docs/evaluation.md` gets a before/after table that names this cause, so the earlier numbers are not
  silently replaced.
- The training data (`scripts/make_labelled_dataset.py`) already numbered frames per sender, so this ADR
  needs no retrain. The retrain in Phase 9-2 (new hard-case runs, physics features) is a separate decision.
- A replayed *telemetry* frame (not a command) is still left to rule (b) and the classifier
  (`duplicate_frame_count`, `time_boot_regressions`). Rule (d) stays narrow, because a constant-payload
  telemetry frame can repeat legitimately.
- `first_malicious_ts` is a *planned* time. Real sends can only be later, so latency measured from it can
  only be overstated, never understated.
