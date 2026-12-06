# Scripts

| Script | Phase | Purpose |
|---|---|---|
| `check_requirements.py` | 2 | checks `docs/requirements.md`: IDs, priorities, traceability, numeric targets (`make check-docs`, CI) |
| `record_fixture.py` | 3a | record live `mav:messages` into a contract-valid JSONL fixture (`--seconds`, `--out`, 5 MB cap) |
| `gcs_fly.py` | 3a | minimal scripted GCS on UDP 14550: discovers drones, arms, takes off, hovers, lands (through the proxy) |
| `make_synthetic_fixture.py` | 3a | deterministic synthetic 3-drone normal flight until a real SITL recording exists |
| `make_labelled_dataset.py` | 3c | labelled synthetic recording (normal flight + the 3b attack generators, decoded by the sensor's decoder) for training/evaluation; `--mini` regenerates `fixtures/synth_mini` (ADR-0004) |
| `seed.py` | 4 | seed users, settings and demo incidents |
| `demo.sh` | 10 | the scripted end-to-end demo (`make demo`) |
| `make_env.py` | 10 | `.env` from `.env.example` with fresh random secrets, matching database URLs, the web origin, and the offline analyst unless `ANTHROPIC_API_KEY` is set; refuses to overwrite without `--force` |
| `setup_wsl.sh` | 10 | one-shot, re-runnable setup of a demo machine (Ubuntu 24.04 / WSL 2): packages, Python 3.11, Node 20, Docker Engine, `make setup`, `.env`, PostgreSQL, model, web build, smoke demo (`docs/laptop-setup.md`) |
| `ci/compose.no-minio.yml` | 10 | compose override without MinIO, used by the CI `compose-stack` job until ADR-0019 is decided |
