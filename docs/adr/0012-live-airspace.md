# ADR-0012: Live airspace — malicious packets, the feed worker, the virtual feed, and what CI measures

- Status: Accepted (2026-12-05). The project owner chose options 1, 1, 1, 1 below when Phase 8b was planned
  (branch `phase-8b-airspace`).
- Context: Phase 8b builds the Live Airspace page: drones placed from telemetry, curved links, packets as
  instanced particles (normal cyan, malicious red and a different shape), a packet inspector, a filtered live
  feed with pause, WebSocket parsing in a Web Worker with updates batched to at most every 100 ms, and a cap
  of 5,000 particles with sampling (FR-53, NFR-26, M-13). CLAUDE.md does not say:
  - how the browser knows which packet is malicious (the `/ws/live` contract has no verdict per message);
  - what runs in the worker, and how a worker reaches the in-memory access token (ADR-0011);
  - whether the feed needs a virtual-list library;
  - how to test 5,000 particles when the mock flight is only about 85 msg/s and CI has no GPU.

## Decision
1. **Malicious = cited evidence, or sent by a flagged sender.** A message is malicious when an alert cites it
   in `evidence_msg_ids`, or when it comes from the sender `(src_ip, src_port, sys_id)` of an evidence packet
   while that alert is not resolved or dismissed. This is the same match a `block_sender` approval uses, and
   it is taken from evidence packets, never from text. Alerts arrive after the first packets of an attack, so
   packets already in flight are recoloured when the alert lands (`ParticleField.recolor`). No contract
   changes. (`web/src/lib/airspace/flags.ts`)
2. **The worker owns the data source.** `web/src/lib/airspace/worker.ts` opens `/ws/live` (or replays the mock
   flight), validates frames, runs the airspace model (roles, positions, routes, flags, link rates) and posts
   one batch per 100 ms; the routes travel as transferable typed arrays. The page hands the worker the
   current access token and answers its refresh requests, so the token still lives in memory only. If the
   worker cannot start, or in tests, the same pipeline runs on the main thread (`createPipelineFeed`).
   Node roles come from the proxy's own addressing, not from sys-ID guesses: a GCS→drone message from the
   port that drone→GCS traffic is sent to is the GCS; a drone→GCS message from the drone's link port is the
   drone; anyone else is a separate "sender" node (so a GPS spoofer using the drone's own sys ID from another
   port is not mistaken for the drone).
3. **An in-house virtual list.** `web/src/components/ui/VirtualList.tsx` (fixed row height, about 60 lines,
   `aria-setsize`/`aria-posinset` on rows). No new dependency.
4. **`?load=N` for the cap; CI gates CPU budgets, not frame rate.** In mock mode only, `?load=N` adds N msg/s
   of copies of the drones' own telemetry (display only: nothing is sent anywhere), which fills the pool and
   turns sampling on. `web/e2e/perf.spec.ts` runs the 3D page at `load=4000` and gates what does not depend on
   a GPU: the cap holds, sampling is shown, and the airspace's own main-thread work stays within budget
   (p95: particle step < 4 ms, instance upload < 3 ms, one feed batch < 8 ms). The frame rate and long tasks
   are recorded but not gated: CI renders WebGL in software. M-13 (median ≥ 55 fps, p5 ≥ 45 fps) is measured
   on the demo laptop with the same URL and recorded in `docs/progress.md`.

Also part of this phase (follow from CLAUDE.md, not separate choices):
- Particles live in a fixed pool (`ParticleField`): typed arrays allocated once, a ring that overwrites the
  oldest slot, positions written into pre-allocated arrays, and only the translation of each instance matrix
  updated per frame. Sampling keeps exactly 1 in 1/p packets (an accumulator, not a random draw), with a
  quarter of the budget kept for malicious packets so a normal flood never hides an attack.
- Shape per class: spheres and octahedra in 3D, circles and triangles in 2D and in the legend.
- Pause stops the scene clock (particles freeze in place, so one can be clicked) and freezes the feed.
- Reduced motion: no particles; every link shows its message rate.
- The 2D view (Canvas 2D, top-down) is driven by the same engine.

## Consequences
- An alert whose evidence includes a legitimate endpoint would paint that endpoint red until the alert is
  resolved. The page shows what the detector says; it does not second-guess it.
- If the worker never saw a cited packet (it arrived before the page opened), only the cited IDs are marked;
  the sender is not flagged.
- Measured in the cloud container (software WebGL): at about 4,700 particles the particle step p95 was
  0.3 ms, the upload 0.2 ms and a feed batch 0.2 ms, against a 16.7 ms frame. React re-renders of the page
  (ten per second at most) are not in those budgets; they appear in the recorded long tasks.
- The `?render=` override now also applies after a client-side navigation (it used to be read once per tab,
  so the redirect after signing in ignored it).
