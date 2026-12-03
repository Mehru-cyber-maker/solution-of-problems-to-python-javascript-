PYTHON ?= python

.PHONY: lint test fmt bench
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
# Latency (NFR-3) and 3x-load throughput (NFR-6) benchmarks: need redis-server; write bench_results/*.json.
# Full NFR-6 run: make bench BENCH_LOAD_S=600
bench:
	$(PYTHON) -m pytest tests/bench -m bench -s
