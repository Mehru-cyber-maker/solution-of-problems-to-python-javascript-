# Web — DroneNet Sentinel 3D dashboard

**Status:** Phase 8a (foundation), 8b (Live airspace) and 8c (the dashboard pages, on mock data and on the real
backend) done. 8a: design
system, app shell with sign-in and roles, mock and live data sources, render-mode check with 2D fallback, dev FPS
overlay, the landing page with the exploding drone. 8b: `/airspace` — drones placed from telemetry, curved links,
packets as instanced particles (cyan spheres / red octahedra; circles / triangles in 2D), a packet inspector, a
virtualised feed with filters and pause, the feed parsed in a Web Worker (ADR-0012). 8c-1: `/graph`, `/alerts`
with the agent panel and approvals, `/forensics` replay and `/reports` with PDF export, on an in-browser mock
backend (ADR-0013). 8c-2: the same pages on the real backend through a REST client, the refresh token in an
httpOnly cookie so a reload keeps you signed in (ADR-0014), an offline banner, and Playwright against the real
stack. `/anatomy` arrives in 8d.

## Purpose

Next.js (App Router, TypeScript strict) dashboard with React Three Fiber, Drei, GSAP and Zustand. It runs fully on
mock data with `NEXT_PUBLIC_DATA_SOURCE=mock` (the default), so it can be demoed without the backend.

## Run

```bash
nvm use            # Node 20 (see ../.nvmrc)
npm ci
npm run dev        # http://localhost:3000
```

Mock mode needs nothing else. Sign in with a demo account (shown on the login page):

| Account                 | Password       | Role    |
| ----------------------- | -------------- | ------- |
| `admin@demo.sentinel`   | `demo-admin`   | admin   |
| `analyst@demo.sentinel` | `demo-analyst` | analyst |

Live mode: start the backend (`make up` at the root), then
`NEXT_PUBLIC_DATA_SOURCE=live NEXT_PUBLIC_API_URL=http://localhost:8000 NEXT_PUBLIC_WS_URL=ws://localhost:8000/ws/live npm run dev`.
The access token stays in memory; the refresh token is an httpOnly, `SameSite=Strict` cookie scoped to
`/api/auth` (ADR-0014), so a reload signs you back in silently. The UI and the API must be on the same site
(`localhost` with any ports is fine) and the backend's `CORS_ORIGIN` must be the UI's origin. Over plain http on a
host other than `localhost`/`127.0.0.1`, set `REFRESH_COOKIE_SECURE=false` on the backend.

Useful switches:

- `?render=2d` / `?render=3d` overrides the GPU heuristic (remembered for the tab). Without WebGL 2 the page
  always stays 2D.
- The FPS / draw-call overlay shows in `npm run dev` only (bottom-right).
- `?load=N` (mock mode only, up to 20,000) adds N msg/s of synthetic drone telemetry so the airspace reaches its
  particle cap: `/airspace?render=3d&load=4000`. The page shows a "Synthetic load" badge while it is on.
- `NEXT_PUBLIC_MAX_PARTICLES` changes the particle cap (default 5,000).

## Live airspace (Phase 8b, ADR-0012)

- **Data path:** a Web Worker (`src/lib/airspace/worker.ts`) owns the data source (the `/ws/live` socket or the
  mock replay), validates frames, runs the airspace model and posts one batch per 100 ms. The page keeps the
  access token in memory and hands it to the worker. Without Worker support the same pipeline runs in the page.
- **Malicious packets:** cited as alert evidence, or sent by the sender `(ip, port, sys_id)` of an alert's
  evidence while that alert is open. Packets already in flight turn red when the alert arrives.
- **Particles:** a fixed pool (no per-frame allocation), capped at `NEXT_PUBLIC_MAX_PARTICLES`; above the
  budget 1 in N packets is drawn and the rate is shown, with a quarter of the budget kept for malicious packets.
- **Inspect a packet:** click it (pause first to freeze the scene), or open any row of the feed (keyboard too).
- **Frame rate (M-13):** check it on the demo laptop: `npm run dev`, open `/airspace?render=3d&load=4000`,
  wait until the stats say "drawing 1 in …", read the FPS overlay for a minute, and record median and low in
  `docs/progress.md`. CI has no GPU, so `e2e/perf.spec.ts` gates the CPU side only.

## Dashboard pages (Phase 8c-1, ADR-0013)

- **One API interface:** pages call `SentinelApi` (`src/lib/api/sentinel.ts`), typed with the backend's OpenAPI
  types. In mock mode `MockServer` (`src/lib/data/mock/server.ts`) answers it in the browser with the backend's
  rules (admin only, reasons, four-eyes, expiry); its responses are checked against `openapi.json` in tests.
  Mock state lives in the tab and resets on reload.
- **History and live data agree:** the feed and the mock server share one timeline that starts five minutes
  before sign-in. Approving a block drops the attacker's packets from then on; the next attack from that sender
  raises no alert.
- **Try it:** sign in as admin, open `/alerts?status=awaiting_approval`, pick a command-injection alert,
  approve the block with a reason, and watch the alert resolve. As analyst you can request a block and chat,
  but not approve.
- `/graph?render=2d|3d` — who talks to whom; flagged senders are red with a different shape and a ⚠ label.
- `/forensics?alert=<id>` — replay the window around an alert at 0.5×–8×, with the agent's steps as they happened.
- `/reports?id=<id>` — Markdown as text (never HTML), citations open the packet, "Download PDF" builds it in the
  browser (`@react-pdf/renderer`, loaded on click).

## Live mode (Phase 8c-2, ADR-0014)

- **REST client:** `createHttpApi` (`src/lib/api/http.ts`) implements `SentinelApi` with the generated
  `openapi-fetch` client. Every call carries the in-memory access token; a 401 triggers one refresh from the
  cookie and one retry. Errors keep the backend's `detail` text (four-eyes, expired approval, ...).
- **Offline banner:** shown when the REST API cannot be reached (a network error, or a gateway's 502–504 page) or
  the `/ws/live` feed is reconnecting. The backend's own 503s (no PCAP storage, agent not running) carry a
  `detail` and do not count. While offline, approve/reject/request/status forms and chat are disabled; the shell
  re-checks every 5 s and clears the banner when the backend answers.
- **PCAPs:** `/forensics` lists the sensor's captures and downloads one through a short-lived pre-signed URL.

## Test and lint

```bash
make test             # vitest: tokens + contrast, contract types, mock timeline, store, auth, render mode, landing,
                      #   airspace model, flags, particles + sampling, feed pipeline + worker, virtual list,
                      #   mock server (OpenAPI-checked), alert merging, graph, replay clock, report Markdown
make lint             # eslint (no `any`) + prettier --check + tsc --noEmit
make check-generated  # generated files match their generators (see below)
make e2e              # build (mock) + Playwright: navigation, mock mode, 2D fallback, landing, airspace, perf, axe,
                      #   alerts + approvals, graph, forensics, reports + PDF
make e2e-live         # build (live, in .next-live) + Playwright against the real backend (see below)
make lighthouse       # build (mock) + Lighthouse on / and /login: performance and accessibility >= 90
make fmt
```

`make e2e` and `make lighthouse` serve the standalone production build on 127.0.0.1:3100
(`node scripts/serve-standalone.mjs`, the same layout as the Docker image). If something else holds the port,
the run fails or reuses that server: stop it first. Lighthouse uses Playwright's Chromium; set `CHROME_PATH`
to use another. Reports land in `playwright-report/` and `lighthouse-report/` (git-ignored).

`make e2e-live` (`playwright.live.config.ts`, specs in `e2e-live/`) starts Redis and the backend as local
processes with `python -m e2e.webstack` (from `e2e/`; it reuses the Phase 7 harness), seeds one command-injection
attack and waits until the Sentinel agent asks for an approval. Then a live-mode build on 127.0.0.1:3300 talks to
the backend on 127.0.0.1:18080. It needs `redis-server` on the PATH, the Python packages installed
(`pip install -e common -e sensor -e ml -e backend -e e2e`), and PostgreSQL 16 with pgvector: set
`E2E_DATABASE_URL` or `TEST_DATABASE_URL` (a throw-away database is created and dropped). Pass
`PYTHON=/path/to/python` if `python` is not that environment. The tests cover cookie sign-in and reload, an analyst
who cannot approve, admin approve → active block → `block_sender` on `mav:control`, the PCAP list with no storage,
the offline banner, and sign-out clearing the cookie.

## Generated files

| File                                  | Generator                     | Source                                                                    |
| ------------------------------------- | ----------------------------- | ------------------------------------------------------------------------- |
| `src/lib/contracts/types.ts`          | `npm run gen:contracts`       | `../contracts/*.schema.json`                                              |
| `public/mock/flight.json`             | `npm run gen:mock`            | `../fixtures` recorded flight                                             |
| `public/models/drone.glb`             | `npm run gen:drone`           | `scripts/build-drone-glb.mjs` (procedural, meshopt, < 1 MB)               |
| `src/content/headline.json`           | `npm run gen:headline`        | the e2e run cited in `../docs/evaluation.md`                              |
| `src/content/components.json`         | `npm run gen:components`      | `../common/dronenet_common/components.yaml` (ADR-0015)                    |
| `public/models/anatomy.glb`           | `npm run gen:anatomy`         | `scripts/build-anatomy-glb.mjs` + `components.yaml` (procedural, meshopt) |
| `src/content/anatomy-evaluation.json` | `npm run gen:anatomy-metrics` | the tables in `../docs/evaluation.md` (mock-mode figures)                 |
| `src/lib/api/schema.d.ts`             | `make api-client` (root)      | backend OpenAPI                                                           |

## Layout

```
src/app/              routes: / (landing), /login, (app)/{overview,airspace,graph,alerts,forensics,reports,anatomy}
src/components/       shell/ (sidebar, top bar, guard), landing/ (drone stage, poster, canvas), overview/,
                      airspace/ (view, 3D canvas, 2D view, inspector, feed, engine), alerts/, agent/ (timeline,
                      citations), graph/, forensics/, reports/ (Markdown view, PDF), anatomy/ (view, 3D canvas, 2D schematic,
                      panel, ghost drone), ui/ (incl. VirtualList), dev/
src/design/           tokens.ts (mirrors globals.css @theme) + WCAG contrast helpers
src/lib/api/          SentinelApi interface + generated OpenAPI types
src/lib/data/         DataSource interface, mock/ (timeline, scripted attacks, synthetic load, mock server, overlay),
                      live.ts (/ws/live), store.ts
src/lib/{alerts,graph,forensics,reports}/  page logic (merging, graph state, replay clock, Markdown parser)
src/lib/anatomy/      catalogue, live risk, metrics/SHAP (same rules as the backend), scene maths, ghost track
src/lib/airspace/     model (roles, positions, routes), flags, particles + sampling, scene curves, feed + worker
src/lib/auth/         roles + nav (deny by default), mock and live auth, AuthProvider
src/lib/gpu/          render-mode decision (2D fallback)
e2e/                  Playwright specs (mock data only)
scripts/              generators, serve-standalone.mjs, lighthouse.mjs
```

## Version notes

- Node 20 LTS is the target, so **vitest 4** is used (vitest 5 needs Node ≥ 22).
- `overrides.vite` pins Vite 7: with Vite 8, an optional devtools peer pulls in vitest 5 and npm's resolver crashes.
- `overrides.playwright-core` pins 1.63.0 so `@axe-core/playwright` uses the same core as `@playwright/test`
  (and the browser preinstalled in the cloud container).
- TypeScript is pinned to 5.9 because `eslint-config-next` 16.5 supports TypeScript < 6.1; ESLint stays on 9 for the
  same plugin-compatibility reason.
