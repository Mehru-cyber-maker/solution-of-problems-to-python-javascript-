# ADR-0011: Web foundation — data sources, sessions, generated types, procedural model, render mode

- Status: Accepted (2026-12-04). The project owner chose options 1–4 below when Phase 8a was planned
  (branch `phase-8a-web`); points 5–7 follow from CLAUDE.md and were not separate choices.
- Context: Phase 8a builds the base every later web phase stands on. CLAUDE.md fixes the stack (Next.js,
  R3F, GSAP, Zustand), the mock-data requirement (FR-52) and the 3D UI rules. It does not say:
  - where the drone model comes from (no artist, no licensed asset, must stay < 1 MB);
  - where the browser keeps its JWTs;
  - how the web keeps its types in step with `contracts/`;
  - what the landing page may claim about results;
  - when "the device is low-end" (FR-57), so 2D is used.

## Decision
1. **Procedural drone model.** `web/scripts/build-drone-glb.mjs` builds `public/models/drone.glb` from
   three.js primitives: one node per service layer (names shared with `src/components/landing/layers.ts`),
   geometry merged per material within each layer, quantised and meshopt-compressed (41 KB). Output is
   deterministic, so `npm run check:generated` fails when the committed file and the script disagree.
   Meshopt, not Draco: its decoder ships inside three.js, so nothing is fetched from a CDN.
2. **Tokens in memory in live mode.** Live-mode access and refresh tokens are held in memory only and the
   access token is refreshed 60 s before it expires; reloading the page means signing in again. Mock mode
   keeps its fake session in `sessionStorage` (no secret is involved: the demo accounts are public). An
   httpOnly refresh cookie set by the backend is the better design. It changes the backend's auth API, so it
   is deferred to Phase 8c and needs its own ADR.
3. **Contract types are generated.** `web/scripts/gen-contracts.mjs` turns `contracts/*.schema.json` into
   `src/lib/contracts/types.ts`. A Vitest test validates the mock feed against the same schemas with ajv, and
   `check:generated` catches drift. The REST types still come from the backend's OpenAPI (Phase 4).
4. **The landing page shows measured numbers only.** `web/scripts/build-headline.mjs` copies headline figures
   from the e2e run cited in `docs/evaluation.md` into `src/content/headline.json`. The page shows that run's
   ID and also states the targets that run did not meet.
5. **One `DataSource` interface, two implementations.** `createMockSource` replays the recorded fixture flight
   plus four scripted attack episodes (60 s cycle, deterministic IDs and UUIDs, evidence fixed when the alert is
   raised). `createLiveSource` speaks `/ws/live` with the ADR-0006 subprotocol auth. Both feed one Zustand
   store. `NEXT_PUBLIC_DATA_SOURCE` picks the source; anything but `live` means mock, so a demo never needs the
   backend. In mock mode the top bar reads "Mock feed", never "Live".
6. **Render-mode heuristic.** 2D is chosen when WebGL 2 is missing, the renderer is a software one
   (SwiftShader, llvmpipe, …), device memory < 4 GB, fewer than 4 cores, or data saver is on.
   `?render=2d|3d` overrides the heuristic for demos and tests (remembered per tab), but nothing turns on 3D
   without WebGL 2.
7. **3D is lazy.** The landing canvas is a `next/dynamic` import (`ssr: false`) loaded after
   `requestIdleCallback`. An SVG poster of the exploded drone paints first and stays as the 2D fallback and the
   reduced-motion view. The canvas stops rendering (`frameloop="never"`) when it is off-screen.

## Consequences
- The landing page paints without WebGL work: Lighthouse (mobile emulation) gives 97–99 performance and 100
  accessibility on `/` and `/login`, with LCP ≈ 0.76 s.
- Headless browsers (SwiftShader) get the 2D view. The e2e suite forces 3D with `?render=3d` where it needs the
  canvas. Real-GPU frame rate (NFR-26) cannot be measured in CI or in the cloud container; the dev-only FPS
  overlay is there for checking it on the demo laptop.
- Live-mode users sign in again after a reload until the Phase 8c cookie ADR lands.
- The drone model is plain geometry; a nicer model can replace the generator later, provided it keeps the
  five node names and the 1 MB budget (both tested).
- The headline numbers change only when someone reruns `npm run gen:headline` after a new cited e2e run.
