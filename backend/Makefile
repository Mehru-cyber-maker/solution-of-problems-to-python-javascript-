PYTHON ?= python

.PHONY: lint test fmt load eval eval-live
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
# Agent eval set (FR-49). Offline: the reference analyst and the no-LLM baseline; writes
# ../docs/evals/agent-eval-*.md|json. Needs a PostgreSQL server (EVAL_SERVER_URL, default
# TEST_DATABASE_URL); a scratch database is created and dropped. eval-live calls the configured
# LLM (real API calls, real cost): run it whenever PROMPT_VERSION changes.
EVAL_SERVER_URL ?= $(TEST_DATABASE_URL)
eval:
	$(PYTHON) -m agent.evals.run_evals --server-url "$(EVAL_SERVER_URL)" --mode reference --min-score 1.0 --out ../docs/evals/agent-eval-reference
	$(PYTHON) -m agent.evals.run_evals --server-url "$(EVAL_SERVER_URL)" --mode no-llm --out ../docs/evals/agent-eval-no-llm
eval-live:
	$(PYTHON) -m agent.evals.run_evals --server-url "$(EVAL_SERVER_URL)" --mode live --out ../docs/evals/agent-eval-live
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
