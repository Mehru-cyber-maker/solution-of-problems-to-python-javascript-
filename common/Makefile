PYTHON ?= python

.PHONY: lint test fmt
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest --cov=dronenet_common --cov-report=term-missing --cov-fail-under=80
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
