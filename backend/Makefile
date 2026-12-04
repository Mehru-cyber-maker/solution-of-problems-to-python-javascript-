PYTHON ?= python

.PHONY: lint test fmt load
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest
# Phase 4 acceptance: /ws/live at 1,000 msg/s (needs a database and redis-server); writes
# bench_results/ws_load.json. Tune with LOAD_RATE, LOAD_DURATION_S, LOAD_CLIENTS.
load:
	$(PYTHON) -m pytest -m load -s tests/load
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
