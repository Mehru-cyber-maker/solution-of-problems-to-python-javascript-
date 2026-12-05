# ADR-0001 — Monorepo with JSON Schema contracts as the source of truth

- **Status:** Accepted (Phase 1, 2026-12-03)
- **Deciders:** project owner (approved the Phase 1 plan)

## Context
Five services (sensor, attacks, ml, backend + agent, web) in two languages exchange data through Redis
streams and a WebSocket. If each service defines its own data shapes they drift, and the bugs show up only
end-to-end (for example a feature computed differently at training and inference time, or an alert the UI
cannot render). A final-year project also needs one place an examiner can read to understand the data.

## Decision
1. **One monorepo** with a folder per service plus `common/` (`dronenet_common`), `contracts/`, `fixtures/`,
   `scenarios/`, `docs/`, `scripts/`. One branch and PR per phase; one CI workflow with a job per service.
2. **`contracts/*.schema.json` (JSON Schema 2020-12) are the source of truth.** `defs.schema.json` holds every
   shared enum and format (attack types, statuses, IDs), referenced by file name from the other schemas.
   `contracts/examples/` holds one valid example per contract.
3. **Pydantic v2 models in `dronenet_common`** mirror the schemas. Tests prove, for every contract: the example
   validates against schema and model and round-trips; 61 invalid cases are rejected by both; field names,
   required fields and enum values are identical (a parity test walks schema and model together). Models are
   frozen, reject unknown fields, and are strict for numbers and booleans (`"42"` is not an int).
   Web TypeScript types are generated from the same schemas/OpenAPI in Phase 8a (openapi-typescript).
4. **One Postgres image** with TimescaleDB and pgvector: `timescale/timescaledb-ha:pg16`. Extensions are
   created by the first Alembic migration (Phase 4), not by init scripts.
5. **Clarifications of CLAUDE.md** (not covered there, decided here):
   - Redis stream entries have one field, `data`, holding the contract as compact JSON (`streams.encode_entry`).
   - `/ws/live` `messages` items are `{"id": "<stream id>", "msg": {<mav:messages entry>}}` so the UI knows each
     message's ID (needed for evidence links) without changing the `mav:messages` contract.
   - `raw_hex` may be absent or `null`; `alert.evidence_msg_ids` needs at least one ID (a block target is always
     derived from evidence); `control.expires_at` must be later than `ts`; agent `mode` is `investigation | chat`;
     threats with `simulated: false` must have `scenario: null` and `attack_type: null`.
   - Rules JSON Schema cannot express (NaN/Inf inside payloads, IP syntax, expiry order) are enforced by the models.
6. **Dependency-confusion guard:** services do not declare `dronenet-common` as a pip dependency; it is installed
   from `../common` next to them (Makefile, CI, Dockerfiles), so pip can never fetch a same-named PyPI package.

## Consequences
- Every later phase imports `dronenet_common` and runs `dronenet_common.schemas.validate()` in its contract test.
- Changing a contract means editing the schema, the model and the example together, or CI fails. A breaking
  change bumps `schema_version` and needs a new ADR.
- Docker images are built from the repo root (`docker build -f sensor/Dockerfile .`) so they can copy
  `common/` and `contracts/`.
