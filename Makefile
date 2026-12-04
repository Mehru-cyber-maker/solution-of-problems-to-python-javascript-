# DroneNet Sentinel — root Makefile. Every target delegates to the services.
#   make setup   create .venv (Python 3.11) with every Python service installed in editable mode, + web deps
#   make lint    lint everything          make test   test everything          make fmt   format everything
#   make up / down / logs / ps            infrastructure via docker compose
#   make check-docs                       requirements traceability check (Phase 2 acceptance)
#   make api-client                       regenerate the web API types from the backend OpenAPI
#   make e2e     full-stack evaluation (Phase 7, ~70 min)   make e2e-quick   smoke version (~12 min)
#   make demo    scripted demo (Phase 10)

PY_SERVICES := common sensor attacks ml backend e2e
SERVICES    := $(PY_SERVICES) web

PYTHON_BIN ?= python3.11
VENV       := $(CURDIR)/.venv
# Service Makefiles use $(PYTHON); CI overrides it with the runner's python.
PYTHON     ?= $(VENV)/bin/python
export PYTHON

.PHONY: help setup setup-py setup-web lint test fmt up down logs ps config check-docs api-client \
        e2e e2e-quick demo clean \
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
	@echo "make demo is implemented in Phase 10 (scripts/demo.sh)." && exit 1

clean:
	rm -rf $(VENV) web/node_modules web/.next
	find . -type d \( -name __pycache__ -o -name .pytest_cache -o -name .ruff_cache \) -prune -exec rm -rf {} +
