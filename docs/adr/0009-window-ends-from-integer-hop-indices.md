# ADR-0009: Window ends from integer hop indices

- Status: Accepted (2026-12-04). The project owner approved the fix after Phase 6 (branch
  `fix-hop-drift`).
- Context: Windows are 1 s long and slide every 100 ms (CLAUDE.md "Latency budget"). Phase 3c
  computed window ends by accumulation:
  - the first end was `ceil(ts / 0.1) * 0.1`;
  - each next end was `round(end + 0.1, 9)`.

  At epoch magnitude (~1.8e9 s) a double resolves 2^-22 s (~2.4e-7 s), so rounding to 9 decimals
  does nothing. 0.1 is not a multiple of that resolution, so each step lost ~1e-7 s. The error grew
  linearly with the number of hops:
  - 0.48 ms over the 505 s mini recording;
  - ~7 ms over two hours;
  - now and then an extra window at the end of a stretch of traffic.

  Detection worked, but window ends no longer matched exactly:
  - between offline dataset building (`iter_windows`), live inference (`InferenceEngine`) and the
    agent's `run_anomaly_model`;
  - against the labels.

  A packet exactly on a boundary landed in the wrong window. Synthetic attacks start on whole
  seconds, so this happened once in almost every attack run. The backend tests needed a 1 ms
  tolerance to match windows.

## Decision
1. **Window ends come from integers.** `dronenet_common.features` defines:
   - `HOPS_PER_S = 10`, with `HOP_S = 1 / HOPS_PER_S`;
   - `hop_end(k) = k / HOPS_PER_S`. Integer division in Python is correctly rounded, so this is
     the double nearest the exact decimal boundary;
   - `hop_index(ts)`, the first window that contains `ts`: the smallest `k` with
     `hop_end(k) >= ts`. `ceil(ts * 10)` alone can be off by one, so the result is checked
     against `hop_end` itself.
2. **Every windowing path counts hops with an integer** and never adds `HOP_S`:
   - `iter_windows` (dataset building);
   - `InferenceEngine.advance`, including its skip over long silences. `next_end` stays as a
     read-only property.

   `iter_windows` now takes `hops_per_s: int` instead of `hop_s: float`. No caller passed it.
3. **Window starts are unchanged.** A window's start is `end - 1.0`, which is exact for these
   magnitudes, so the contents rule (`end - 1 < ts <= end`) is the same as before.
4. **No contract changes.** No stream entry carries a window end. The alert `ts` of a model alert
   is a window end, and it is now exactly a multiple of 0.1 s.

## Consequences
- **Offline and live windows are bit-identical.** Tests cover:
  - boundary cases;
  - `hop_index` / `hop_end` round trips at epoch magnitude;
  - a two-hour run whose ends are exactly `k / 10` (it fails on the old code);
  - live inference against `iter_windows` over 45 minutes with a silence in between, with equal
    window ends and features.

  The backend's agent-tool test now matches windows exactly.
- **The dataset hash changes**, so the model was retrained and re-evaluated:
  - `016feb82…` → `98ccb8ba…`;
  - 526,302 → 526,293 windows;
  - 7 of the 8 attack classes gain the window that ends exactly at a run's first packet.

  `docs/dataset_card.md` and `docs/evaluation.md` are regenerated. The new model is
  `xgb-2026-12-04-9428`. Every metric target is still met:
  - macro-F1 0.993 → 0.989;
  - lowest per-class F1 0.973 → 0.968 (now `spoofed_sysid`);
  - false alarms per hour still 0;
  - latency p95 still 101 ms.

  `docs/progress.md` has the full comparison.
- **Data-time latency p50 falls from 101 ms to 1 ms. This is an artefact, not a speed-up.**
  Synthetic attacks start exactly on whole seconds. The first attack packet now sits in the
  window that ends at the label start, and data time counts the window end, not the moment the
  next packet closes the window. Real traffic is not aligned to the grid. The p95 and p99, which
  the targets use, are unchanged. Phase 7 measures latency end to end on the wall clock.
- **The agent eval cases are rebuilt** (22 cases).
  - With exact boundaries, the model alert for a run's first window is sometimes published before
    the rule alert, so more `block_sender` cases are model alerts.
  - The mini model now raises one marginal false positive on a legitimate GCS mission upload. It
    is a new `dismiss` case.
  - Reference analyst: 100 %. No-LLM baseline: never blocks.
- **Models trained before this change still load and score.** Their windows differ only at exact
  boundaries. They should still be retrained, so that training and serving use the same grid.
