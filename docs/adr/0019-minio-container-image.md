# ADR-0019: MinIO container image after `minio/minio` left Docker Hub

- Status: **Proposed** (2026-12-06). It waits for the project owner's choice: the tech stack is not
  swapped without asking (CLAUDE.md).
- Context:
  - `docker-compose.yml` pulls `minio/minio:latest` and `minio/mc:latest` (overridable with `MINIO_IMAGE`
    and `MINIO_MC_IMAGE`).
  - On 2026-12-06 both repositories answer **404 on Docker Hub**
    (`https://hub.docker.com/v2/repositories/minio/minio/` → "object not found"), and `docker pull` fails
    with "pull access denied ... repository does not exist". A fresh machine therefore cannot start the
    `minio`, `minio-init`, `mlflow`, `backend` or `sensor` services: `backend` and `sensor` wait for
    `minio-init`.
  - Not affected:
    - the demo's plan A (`make demo`, the local stack) and its CI job: they do not use MinIO;
    - `docker compose up -d postgres` (all that plan A needs from compose).
  - Verified in the cloud container on 2026-12-06 with every other service on the real images
    (`docs/laptop-setup.md`): `postgres`, `redis`, `backend`, `ml` and `sensor` built, migrated and became
    healthy, and `make demo ARGS="--stack compose --simulate-peers --auto"` passed. MinIO was left out
    with the override `scripts/ci/compose.no-minio.yml`.

## Options
| Option | For | Against |
|---|---|---|
| A. `quay.io/minio/minio` + `quay.io/minio/mc` | upstream's other registry; nothing else changes | not checked here: the cloud container's network does not allow quay.io; upstream may have stopped publishing there too |
| B. `chainguard/minio` + `chainguard/minio-client` | maintained daily by a known vendor | free tier is `latest` only (pin by digest); distroless, so the `mc ready local` healthcheck and the `minio-init` shell script must change |
| C. `bitnamilegacy/minio` + `bitnamilegacy/minio-client` | known publisher; versioned tags | frozen since 2025-08 (no security updates); different entrypoint and environment variables |
| D. A community fork, e.g. `pgsty/minio` | versioned releases in 2026 | third-party build; must be reviewed before use |
| E. Make MinIO optional (a `pcaps` profile) | the demo does not need it; fewer images | PCAP download and MLflow artefacts are off unless the profile is on; the sensor and backend must tolerate its absence |

## Decision
None yet. Until the owner chooses:
- the laptop runs plan A, which needs only the `postgres` service;
- the CI `compose-stack` job starts the stack with `scripts/ci/compose.no-minio.yml`, so it verifies
  every other image, the migrations on TimescaleDB, the Redis ACLs, the healthchecks and the compose-mode
  demo.

## Consequences
- Once an option is chosen: set the defaults of `MINIO_IMAGE` / `MINIO_MC_IMAGE` (or apply option E),
  check `docker compose up` on a fresh machine, and remove the override from the CI job.
- Whatever the choice, pin a version or digest: `latest` is how this broke without warning.
