# DroneNet Sentinel — root Makefile. Every target delegates to the services.
#   make setup   create .venv (Python 3.11) with every Python service installed in editable mode, + web deps
#   make lint    lint everything          make test   test everything          make fmt   format everything
#   make up / down / logs / ps            infrastructure via docker compose
#   make check-docs                       requirements traceability + architecture diagrams check
#   make api-client                       regenerate the web API types from the backend OpenAPI
#   make e2e     full-stack evaluation (Phase 7, ~40 min)   make e2e-quick   smoke version (~8 min)
#   make demo    scripted demo (Phase 10; ARGS="--auto", "--pace 8", "--stack compose")
#   make demo-reset   clean up after an interrupted demo   make demo-smoke   unattended demo (CI)
#   make demo-video   record the fallback video (mock data)

PY_SERVICES := common sensor attacks ml backend e2e
SERVICES    := $(PY_SERVICES) web

PYTHON_BIN ?= python3.11
VENV       := $(CURDIR)/.venv
# Service Makefiles use $(PYTHON); CI overrides it with the runner's python.
PYTHON     ?= $(VENV)/bin/python
export PYTHON

.PHONY: help setup setup-py setup-web lint test fmt up down logs ps config check-docs api-client \
        e2e e2e-quick demo demo-reset demo-smoke demo-video clean \
        $(addprefix lint-,$(SERVICES)) $(addprefix test-,$(SERVICES)) $(addprefix fmt-,$(SERVICES))

help:
	@grep -E '^#   ' Makefile | sed 's/^#   //'

setup: setup-py setup-web

setup-py:
	test -x $(VENV)/bin/python || $(PYTHON_BIN) -m venv $(VENV)
	$(VENV)/bin/python -m pip install --upgrade pip
	$(VENV)/bin/python -m pip install -e "common[dev]" $(foreach s,$(filter-out common,$(PY_SERVICES)),-e "$(s)[dev]")

setup-web:
	cd web && npm ci

lint: $(addprefix lint-,$(SERVICES))
test: $(addprefix test-,$(SERVICES))
fmt:  $(addprefix fmt-,$(SERVICES))

# Static pattern rules (plain pattern rules are ignored for .PHONY targets).
$(addprefix lint-,$(SERVICES)): lint-%:
	$(MAKE) -C $* lint
$(addprefix test-,$(SERVICES)): test-%:
	$(MAKE) -C $* test
$(addprefix fmt-,$(SERVICES)): fmt-%:
	$(MAKE) -C $* fmt

# Validate the compose file without starting anything (works without a Docker daemon).
config:
	docker compose --env-file .env.example config --quiet && echo "docker-compose.yml OK"
	python3 scripts/check_compose.py

# Full-stack evaluation (e2e/README.md, ADR-0010). Writes e2e/results/ and docs/evaluation.md.
e2e:
	$(MAKE) -C e2e run
e2e-quick:
	$(MAKE) -C e2e quick

check-docs:
	python3 scripts/check_requirements.py
	python3 scripts/check_architecture.py

# OpenAPI document (no database needed) -> web/src/lib/api/{openapi.json,schema.d.ts}. CI fails when
# either is stale.
api-client:
	cd backend && $(PYTHON) -m app openapi --out ../web/src/lib/api/openapi.json
	cd web && npm run gen:api

up:
	@test -f .env || (echo "Missing .env — run: cp .env.example .env  and set the CHANGE_ME values" && exit 1)
	docker compose up -d
	docker compose ps

down:
	docker compose down

logs:
	docker compose logs -f --tail=200

ps:
	docker compose ps

demo:
	scripts/demo.sh $(ARGS)

demo-reset:
	scripts/demo.sh --reset $(ARGS)

# Plan B of docs/demo-fallback.md: a captioned walkthrough on mock data -> web/demo-video/sentinel-demo.webm
demo-video:
	$(MAKE) -C web demo-video

# The demo without a presenter, with short phases; fails if any step does not happen (CI).
demo-smoke:
	scripts/demo.sh --auto --normal-s 8 --probe-s 3 --result $(CURDIR)/e2e/e2e_results/demo/smoke.json $(ARGS)

clean:
	rm -rf $(VENV) web/node_modules web/.next
	find . -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune -exec rm -rf {} +
