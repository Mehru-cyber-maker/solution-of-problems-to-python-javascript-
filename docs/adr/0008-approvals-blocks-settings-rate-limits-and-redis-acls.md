# ADR-0008: Approvals, enforced blocks, the detection-settings channel, rate limits and Redis ACLs

- Status: Accepted (2026-12-04, Phase 6). The project owner approved the plan and chose options
  A/A/A: settings reach the ML service through a new `mav:settings` stream; four-eyes is on by
  default; Redis ACLs (NFR-18) are part of Phase 6.
- Context: ADR-0006 split approvals between phases: Phase 4 creates pending requests, Phase 6
  decides them. CLAUDE.md fixes several rules:
  - only an admin's approval may write `mav:control`;
  - the block target comes from the evidence packets;
  - approvals expire after 15 min and blocks after 1 h unless renewed;
  - thresholds live in admin settings, not in code;
  - auth and chat are rate-limited;
  - only the backend writes `mav:control`.

  It does not fix:
  - how a threshold change reaches the ML process without a restart;
  - what a per-attack-type threshold means;
  - how a decision is delivered to the sensor when Redis is briefly down;
  - who expires a block;
  - whether one admin may both request and approve;
  - where rate-limit counters live;
  - how "only the backend writes" is enforced.

## Decision
1. **Detection settings reach ML through `mav:settings`.** The backend is the only writer.
   - **What an entry holds.** Each entry is a full snapshot (`contracts/detection_settings.schema.json`):
     - the global classifier and Isolation Forest thresholds;
     - one threshold per attack type;
     - the two fast-path rule switches.

     `null` means "not set".
   - **When the backend writes one.** Right after an admin changes a detection key, and once at start-up
     (`settings_dirty`, published by the sweep). A failed publish stays due and is retried.
   - **Ordering.** Read and XADD run under one PostgreSQL advisory lock. So the newest stream entry
     always reflects the newest committed settings, even when two admins save at once.
   - **How ML reads it.** The ML service polls `XREVRANGE mav:settings + - COUNT 1` every
     `ML_SETTINGS_POLL_S` (0.5 s) and applies a new snapshot without a restart. An invalid entry is
     counted and ignored; the settings in force stay.
   - **Precedence:** setting → `ML_*` environment → model bundle.
   - Rejected alternatives:
     - Pub/sub: lost while ML is down.
     - ML reading PostgreSQL: a new credential and dependency for the hot path.
2. **Per-attack-type thresholds.** The classifier alerts when P(attack) ≥ the threshold of the
   predicted attack type.
   - A type with no threshold falls back to the global one, then to the environment, then to the
     bundle.
   - The agent's `decide` applies the same rule, so ML and the agent agree on what "above
     threshold" means.
   - Switched-off fast-path rules keep their state, so switching one back on takes effect at once.
3. **A settings registry** (`app/settings_registry.py`) defines each key's type, bounds, default and
   consumer. `PATCH /api/settings`:
   - admin only, with a mandatory reason;
   - validates every value first and applies all or none;
   - locks the rows and skips no-op values;
   - writes one `settings.change` audit row per key with its old and new value.

   The approval workflow and the agent read the database per request or run. Only detection keys
   need the stream.
4. **Blocks are state; controls are an ordered outbox.** Approving runs one transaction that:
   - decides the approval;
   - writes a `blocks` row (`active`, `expires_at`);
   - writes a `controls` row with an always-identity `seq` and `stream_id NULL`;
   - resolves the alert.

   Publishing happens after commit:
   - unpublished controls go to `mav:control` in `seq` order, under an advisory lock;
   - publishing stops at the first Redis failure, so an `unblock_sender` can never overtake its
     `block_sender`.

   If Redis is down, the decision still stands (`published: false`), and the sweep publishes the
   control when Redis returns. A partial unique index allows at most one active block per sender
   `(src_ip, src_port, sys_id)`. Approving a request for a sender that is already blocked is refused
   with 409; renew the existing block instead.
5. **Expiry: the sensor owns the enforcement clock; the backend keeps the books.**
   - **The sweep** (`APPROVAL_SWEEP_S`, default 5 s):
     - expires pending approvals, recording expiry at `expires_at` and reopening the alert when no
       other request is pending;
     - expires blocks;
     - retries the outbox;
     - publishes a due settings snapshot.
   - **Block expiry writes no control.** The sensor already stopped enforcing at `expires_at` on its
     own clock, so a backend outage can never extend a block.
   - **Renew** publishes a new `block_sender` with a later `expires_at`. The sensor overwrites the
     expiry for the same match.
   - **Unblock** publishes `unblock_sender` with `expires_at` = the block's expiry. The control
     contract requires `expires_at > ts` for every action.
   - An approval that has lapsed is also expired when someone touches it, so it can never be
     approved, even between sweeps.
6. **Four-eyes, on by default** (`approvals.four_eyes`).
   - A block requested by a user (`user:<id>`) must be approved by a different admin.
   - An agent run started manually counts as requested by the user who started it.
   - Automatic agent requests may be approved by any admin.
   - A refused self-approval is audited (`approval.refused`).
   - An admin can switch the rule off for a single-admin lab, with a reason, and that is audited.
7. **Analysts can request blocks.** `POST /api/approvals` takes only `alert_id` and `reason`. The
   request goes through the same function the agent's `block_sender` uses. The target is the first
   evidence sender that is not a configured drone or GCS endpoint. A request cannot carry a target,
   and text in the reason is never parsed.
8. **Rate limits are in-process sliding windows, per backend instance.**

   | Limit | Key | Per minute |
   |---|---|---|
   | login | IP | 5 |
   | refresh | IP | 30 |
   | chat and agent runs (shared) | user | 20 |
   | approval requests, decisions, unblock, renew | user | 30 |
   | settings changes | user | 30 |

   - Every limit is set with `RATE_LIMIT_*_PER_MIN`; 0 switches a limit off.
   - The limit is checked before any work, so a refused chat spends no LLM tokens.
   - Over the limit the response is 429 with `Retry-After`.
   - Failed logins count too.
   - Compose runs one backend. Scaling out would need a shared store behind the same
     `RateLimiter.hit` interface.
9. **Redis ACL users per service** (`scripts/redis_acl.sh`, the Redis container's entrypoint). At
   start, the script writes an ACL file from `REDIS_*_PASSWORD`:
   - it stores SHA-256 hashes only;
   - it refuses placeholders, passwords under 16 characters, non-URL-safe passwords and shared
     passwords, and writes nothing in that case.

   The default user is off. Redis 7 selectors give each service only the stream commands it needs:

   | User | Writes | Reads / consumes |
   |---|---|---|
   | sensor | `mav:messages` | follows `mav:control` |
   | ml | `mav:alerts` | consumer group on `mav:messages`; reads `mav:settings`, `mav:labels` |
   | backend | `mav:control`, `mav:settings`, `agent:steps` | consumer groups on `mav:messages`, `mav:alerts`, `agent:steps`; reads every stream |
   | attacks | `mav:labels` | — |
   | admin | everything | everything (operators, healthcheck) |

   `scripts/check_compose.py` (CI) fails if a service connects without its own user.

## Consequences
- **Proven by the acceptance tests**, which run the real services as their ACL users:
  - an approved block is enforced at the proxy within 1 s (NFR-5);
  - an unblock lifts it within 1 s;
  - nothing is blocked before an admin approves, even when the agent recommends it.
- Settings changes apply live, are audited per key, and cannot reorder.
- A Redis outage can delay a block but never lose or reorder one, and never extends one.
- Residual risks (documented, accepted for the project scope):
  - Consumer-group commands need read-write key access. So `ml` (on `mav:messages`) and `backend`
    can XACK another service's consumer group, which could hide entries from it. They still cannot
    XADD, XDEL or trim those streams.
  - The Redis container holds every service password in its environment, because it generates the
    file.
  - Rate-limit counters reset on a backend restart.
- **Contracts.** New contract `detection_settings` (`schema_version` 1), a new stream, not a breaking
  change. No existing contract changed. The `controls` and `blocks` tables are migration 0003.
- **Ops.** `.env` needs five new passwords. Services run outside compose must put their user in
  `REDIS_URL`. Without one, Redis answers NOAUTH: the sensor then forwards but publishes nothing,
  which is fail-open by design.
