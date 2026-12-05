PYTHON ?= python

.PHONY: lint test fmt load
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
# Needs a database (TEST_DATABASE_URL or Docker for testcontainers) and redis-server; without them the
# database tests skip and the coverage gate (NFR-28) fails on purpose.
test:
	$(PYTHON) -m pytest --cov --cov-report=term-missing:skip-covered --cov-fail-under=80
# Phase 4 acceptance: /ws/live at 1,000 msg/s (needs a database and redis-server); writes
# bench_results/ws_load.json. Tune with LOAD_RATE, LOAD_DURATION_S, LOAD_CLIENTS.
load:
	$(PYTHON) -m pytest -m load -s tests/load
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
