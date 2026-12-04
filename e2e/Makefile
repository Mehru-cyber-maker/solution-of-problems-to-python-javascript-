PYTHON ?= python
# The local stack needs a PostgreSQL 16 server with TimescaleDB and pgvector (a throw-away database
# is created per run): set E2E_DATABASE_URL, e.g. postgresql+asyncpg://postgres@127.0.0.1:5432/postgres
MINI_MODEL ?= .work/mini-model

.PHONY: lint test fmt run quick mini-model clean
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
# Full spec (about 40 min, 7 of them the ML reproduction): 20 runs per attack type, 10 min normal flight.
run:
	$(PYTHON) -m e2e run
# Smoke run (about 8 min): 3 runs per type, 2 min normal flight, no ML reproduction.
quick:
	$(PYTHON) -m e2e run --quick
# A small model trained on the committed fixture (fixtures/synth_mini), for CI where models/ is
# absent (models are never committed). Use it with E2E_MODEL_DIR=e2e/$(MINI_MODEL).
mini-model:
	$(MAKE) -C ../ml dataset train PYTHON=$(PYTHON) \
		DATA=../fixtures/synth_mini DATASET=$(abspath .work/mini.parquet) \
		MODEL=$(abspath $(MINI_MODEL)) CARD=$(abspath .work/mini_card.md)
clean:
	rm -rf .work
