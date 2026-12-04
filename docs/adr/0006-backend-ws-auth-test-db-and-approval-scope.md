# ADR-0006: `/ws/live` authentication, the Timescale-optional test mode, and the Phase 4 / 6 approval split

- Status: Accepted (2026-12-04). Proposed in Phase 4; the project owner confirmed it at the start of
  Phase 6. The Phase 6 half of the approval split is recorded in ADR-0008.
- Context: Phase 4 builds the backend. Five decisions came up that CLAUDE.md and PROMPTS.md do not settle:
  1. **WebSocket authentication.** Every endpoint is authenticated (deny by default), but the browser
     `WebSocket` API cannot set an `Authorization` header. The usual workaround, `?token=<jwt>`, puts the
     access token into reverse-proxy and server access logs, browser history and `Referer` headers.
  2. **Database tests without TimescaleDB.** The acceptance criteria need real PostgreSQL migrations and
     integration tests (testcontainers). CI runners have Docker; the cloud development container this phase
     was built in has no Docker daemon, and installing TimescaleDB there was not possible. Without a fallback,
     no database test could run during development.
  3. **What Phase 4 does with approvals.** Phase 4 must create the approvals table and a `block_sender` tool
     that "only creates a pending approval"; Phase 6 builds the approval workflow. The boundary was not
     written down.
  4. **Incident embeddings.** The senior notes ask for a local model *or* a deterministic embedding so tests
     need no API.
  5. **Live tail vs persistence.** `/ws/live` and the database consumers both read the same streams.

## Decision
1. **Token in the WebSocket subprotocol.** Clients connect with
   `new WebSocket(url, ["dronenet.v1", "bearer." + accessToken])`. The server requires both entries, verifies
   the token exactly like a REST request (signature, expiry against the app clock, active user, live session)
   *before* accepting, and accepts with subprotocol `dronenet.v1` only (the token is never echoed). Refused
   handshakes close with **4401**. When the token expires the server closes the socket with **4401**; the client
   refreshes and reconnects. A client that cannot take even alerts and agent steps (backlog over
   `ws_max_backlog`) is closed with **1013** instead of losing them silently.
2. **`DB_TIMESCALE=required | optional`.** Production and compose use `required`: the migration fails without
   the extension. `optional` exists for tests on a plain PostgreSQL: `messages` stays a plain table and
   `messages_1m` becomes a plain view with the same columns, so every query and API response is identical.
   Tests pick the database in this order: `TEST_DATABASE_URL` → testcontainers with
   `timescale/timescaledb-ha:pg16` (CI) → skip. Timescale-specific checks (hypertable, retention policy,
   continuous aggregate) are marked `timescale` and run in CI.
3. **Phase 4 creates, Phase 6 decides.** Phase 4: the full approvals table (`status`, `requested_by`,
   `decided_by`, `reason`, `expires_at`, `decided_at`, evidence IDs, a partial unique index that allows one
   pending approval per alert, action and target), the `controls` table, read-only REST endpoints for both,
   and the `block_sender` tool. The tool derives the target from the alert's evidence packets (the most
   frequent sender whose endpoint is not a configured drone or GCS endpoint), sets the alert to
   `awaiting_approval` and audits the request. It never writes `mav:control`. Phase 6 adds the admin decision
   endpoint, expiry jobs, the `mav:control` write, unblocking, settings editing and rate limiting.
   The component catalogue and demo endpoints (FR-38/39) belong to Phase 8d.
4. **Deterministic hashing embeddings.** `HashingEmbedder` ("hashing-v1") hashes lower-cased word unigrams and
   bigrams (BLAKE2b) into 384 signed buckets and L2-normalises them. It needs no model download or network,
   and every machine produces the same vectors. 384 dimensions match common local sentence-embedding models,
   so a semantic model can replace it behind the `Embedder` interface without a schema change;
   `incidents.embedding_model` records which embedder produced each row.
5. **Two readers per stream.** Persistence uses the consumer group `backend` (at-least-once delivery, ack after
   commit, idempotent writes). `/ws/live` tails the streams with plain `XREAD` from the newest entry: it
   persists nothing and acknowledges nothing, so it cannot affect delivery.

## Consequences
- The token never appears in a URL. Browsers send the subprotocol list in the `Sec-WebSocket-Protocol`
  header; proxies in front of the API must not log that header. The web client uses `liveProtocols(token)`
  from `web/src/lib/api/client.ts`.
- A long-lived socket stays bounded by the 15-minute access-token lifetime; reconnecting is normal and
  expected client behaviour.
- `optional` mode does not exercise TimescaleDB; CI does. A green local run without the `timescale` tests is
  not the full acceptance, and `docs/progress.md` says so.
- Until Phase 6, a pending approval can expire only when `block_sender` is called again for the same target
  (the stale row is marked `expired` and audited). Nothing blocks traffic before Phase 6.
- Hashing embeddings measure shared vocabulary, not meaning. That fits incident search over Sentinel's own
  structured vocabulary (attack types, message types, sys_ids, endpoints, feature names), but would miss
  paraphrases. The `Embedder` interface makes swapping in a model straightforward.
