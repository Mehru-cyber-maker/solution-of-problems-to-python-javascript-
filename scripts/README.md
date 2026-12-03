# Scripts

| Script | Phase | Purpose |
|---|---|---|
| `check_requirements.py` | 2 | checks `docs/requirements.md`: IDs, priorities, traceability, numeric targets (`make check-docs`, CI) |
| `record_fixture.py` | 3a | record a short SITL session into `fixtures/` |
| `seed.py` | 4 | seed users, settings and demo incidents |
| `demo.sh` | 10 | the scripted end-to-end demo (`make demo`) |
