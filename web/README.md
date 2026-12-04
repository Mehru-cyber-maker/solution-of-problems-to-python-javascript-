# Web — DroneNet Sentinel 3D dashboard

**Status:** Phase 8a (foundation) done: design system, app shell with sign-in and roles, mock and live data
sources, render-mode check with 2D fallback, dev FPS overlay, and the landing page with the exploding drone.
Page content arrives in 8b (live 3D airspace), 8c (graph, alerts, agent panel, replay, reports) and 8d (Drone
Anatomy); until then those pages show what they will contain.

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
Live tokens are kept in memory only, so a reload asks you to sign in again (ADR-0011).

Useful switches:

- `?render=2d` / `?render=3d` overrides the GPU heuristic (remembered for the tab). Without WebGL 2 the page
  always stays 2D.
- The FPS / draw-call overlay shows in `npm run dev` only (bottom-right).

## Test and lint

```bash
make test             # vitest: tokens + contrast, contract types, mock timeline, store, auth, render mode, landing
make lint             # eslint (no `any`) + prettier --check + tsc --noEmit
make check-generated  # generated files match their generators (see below)
make e2e              # build (mock) + Playwright: navigation, mock mode, 2D fallback, landing, axe a11y
make lighthouse       # build (mock) + Lighthouse on / and /login: performance and accessibility >= 90
make fmt
```

`make e2e` and `make lighthouse` serve the standalone production build on 127.0.0.1:3100
(`node scripts/serve-standalone.mjs`, the same layout as the Docker image). If something else holds the port,
the run fails or reuses that server: stop it first. Lighthouse uses Playwright's Chromium; set `CHROME_PATH`
to use another. Reports land in `playwright-report/` and `lighthouse-report/` (git-ignored).

## Generated files

| File                         | Generator                | Source                                                      |
| ---------------------------- | ------------------------ | ----------------------------------------------------------- |
| `src/lib/contracts/types.ts` | `npm run gen:contracts`  | `../contracts/*.schema.json`                                |
| `public/mock/flight.json`    | `npm run gen:mock`       | `../fixtures` recorded flight                               |
| `public/models/drone.glb`    | `npm run gen:drone`      | `scripts/build-drone-glb.mjs` (procedural, meshopt, < 1 MB) |
| `src/content/headline.json`  | `npm run gen:headline`   | the e2e run cited in `../docs/evaluation.md`                |
| `src/lib/api/schema.d.ts`    | `make api-client` (root) | backend OpenAPI                                             |

## Layout

```
src/app/              routes: / (landing), /login, (app)/{overview,airspace,graph,alerts,forensics,reports,anatomy}
src/components/       shell/ (sidebar, top bar, guard), landing/ (drone stage, poster, canvas), overview/, ui/, dev/
src/design/           tokens.ts (mirrors globals.css @theme) + WCAG contrast helpers
src/lib/data/         DataSource interface, mock/ (timeline, scripted attacks), live.ts (/ws/live), store.ts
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
