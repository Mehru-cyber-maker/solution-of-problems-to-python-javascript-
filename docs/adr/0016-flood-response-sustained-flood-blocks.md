# ADR-0016: Flood response — a sustained flood may be blocked, a short burst is monitored

- Status: Accepted (2026-12-05). The project owner approved this in the Phase 9-2 plan: "a sustained flood
  (more than N s above the rate limit) from a non-drone, non-GCS endpoint leads to `block_sender` after
  approval; short bursts stay `monitor`. Record it in ADR-0016 and in the agent eval set."
- Context: review finding D-3 (`docs/review.md`). In the Phase 7 run, two of the three flood runs ended
  with `monitor`, so the flood kept running. The recording (Redis AOF of `e2e-20261204T194438Z-67fc`)
  shows why:
  - The agent investigates an alert as soon as it is first published. A flood's first publication
    cites 16 packets (8 when the classifier first typed it `telemetry_tampering`). The reference
    analyst's flood rule needed at least 20 evidence packets at 20/s or more, so it answered
    `monitor`. Later publications of the same alert cite 50 packets, but the investigation was
    already over.
  - The rule measured the *evidence list*, not the sender's traffic, and it could not tell a sustained
    flood from a short burst.
  - At the moment of the first alert, a flood has been running for a fraction of a second, so nobody
    can yet know whether it will last.

## Decision
1. **Measure the flood, per endpoint, in the traffic statistics.** `get_traffic_stats` counts each
   endpoint's messages per whole second of capture time and reports:
   - `first_ts` and `last_ts`;
   - `peak_per_s`;
   - `flood_s`: the longest run of consecutive seconds with at least `AGENT_FLOOD_RATE_PER_S` messages
     (default 20, about the total rate of a whole PX4 telemetry link).

   The result also states the policy (`flood_rate_per_s`, `flood_sustained_s`), so the model sees the
   rule it is held to.
2. **Sustained means `flood_s` ≥ `AGENT_FLOOD_SUSTAINED_S`** (default 3 whole seconds). A burst shorter
   than 2 s can never reach that, wherever it falls on the second boundaries.
3. **Hold the investigation of a `flooding` alert** for `AGENT_FLOOD_HOLD_S` (default 4 s, at least the
   sustained length). Its traffic statistics run to `alert.ts + AGENT_FLOOD_HOLD_S`. Detection is not
   delayed: the alert is published, stored and shown at once, and only the agent's decision waits.
   Other attack types are investigated immediately, as before.
4. **Code has the last word (`agent.decide`).** For a `flooding` alert, `block_sender` stands only if an
   outside sender in the alert's evidence is a sustained flooder in those statistics. Otherwise it is
   downgraded to `monitor`, with a guardrail step that says why. Every other guardrail still applies:
   - the target comes from the evidence packets;
   - configured drone and GCS endpoints are never targets;
   - an admin must approve;
   - the block expires.
5. **The analysts follow the same rule.**
   - The reference analyst blocks a flood only when the statistics show a sustained flooder, and cites
     them.
   - The investigation prompt says the same (`PROMPT_VERSION` `sentinel-v2`).

   The eval set holds two flood cases from different runs (`case-04`, `case-05`, both sustained,
   expected `block_sender`). The eval window now runs to 6 s after the alert, to cover the hold.
6. **Short bursts are covered by tests, not by the eval set.** The committed mini recording has no short
   flood. Adding one would change the fixture that every ML test and hash depends on. Instead,
   `backend/tests/agent/test_flood_policy.py` runs the whole graph on a seeded 6 s flood and a seeded
   1 s burst:
   - the reference analyst decides `block_sender` and `monitor` respectively;
   - a model that recommends a block for the burst is overruled.

## Consequences
- A flood's block request reaches the admin about 4 s after detection, instead of never.
- A flood shorter than about 2 s is never blocked. It is short by definition, and the `monitor` report
  still records it.
- A flood that the classifier first types as something else (e.g. `telemetry_tampering`) is investigated
  at once and gets no flood-based block. With the retrained model (ADR-0018) the Phase 9-2 e2e rerun
  shows how often that still happens.
- The policy is three environment variables, with no admin setting yet. Moving them into the admin
  settings later would follow ADR-0008.
- The prompt change means the live eval (`make eval-live`) must be rerun and reported against
  `sentinel-v2`.
