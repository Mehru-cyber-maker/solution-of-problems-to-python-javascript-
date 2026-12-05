# Web — DroneNet Sentinel 3D dashboard

**Status:** skeleton (Phase 1): tooling, config and one tested module (`src/lib/config.ts`). Pages arrive in
Phase 8a (foundation), 8b (live 3D airspace), 8c (graph, alerts, agent panel, replay) and 8d (Drone Anatomy).

## Purpose

Next.js (App Router, TypeScript strict) dashboard with React Three Fiber, Drei, GSAP and Zustand: landing page,
live 3D airspace, 3D network graph, alerts + agent panel, forensics replay, reports, login and `/anatomy`.
Runs fully on mock data with `NEXT_PUBLIC_DATA_SOURCE=mock` (the default), so it can be demoed without the backend.

## Run

```bash
nvm use            # Node 20 (see ../.nvmrc)
npm ci
npm run dev        # http://localhost:3000 (from Phase 8a)
```

## Test and lint

```bash
make test          # vitest
make lint          # eslint (no `any`) + prettier --check + tsc --noEmit
make fmt
```

## Version notes

- Node 20 LTS is the target, so **vitest 4** is used (vitest 5 needs Node ≥ 22).
- `overrides.vite` pins Vite 7: with Vite 8, an optional devtools peer pulls in vitest 5 and npm's resolver crashes.
- TypeScript is pinned to 5.9 because `eslint-config-next` 16.5 supports TypeScript < 6.1; ESLint stays on 9 for the
  same plugin-compatibility reason.
