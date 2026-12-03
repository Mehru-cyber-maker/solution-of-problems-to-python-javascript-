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
