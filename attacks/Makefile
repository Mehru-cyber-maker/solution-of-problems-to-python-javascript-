PYTHON ?= python

.PHONY: lint test fmt
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
