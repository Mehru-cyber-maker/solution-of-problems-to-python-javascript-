# 3D models

Both models are generated from code in this repository (no third-party assets), under the project's licence:

| File | Generator | Notes |
| --- | --- | --- |
| `drone.glb` | `scripts/build-drone-glb.mjs` | Landing page: one node per service layer (ADR-0011) |
| `anatomy.glb` | `scripts/build-anatomy-glb.mjs` | Drone Anatomy: one node per catalogue component plus `shell`; part positions are the catalogue camera targets (ADR-0015) |

Both are procedural low-poly geometry (three.js primitives), quantised and meshopt-compressed, and rebuilt
byte-for-byte by `npm run check:generated`.
