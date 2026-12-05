PYTHON ?= python
# Synthetic dataset location (scripts/make_labelled_dataset.py) and pipeline outputs.
DATA ?= ../data/synth
DATASET ?= ../data/dataset.parquet
MODEL ?= ../models/current
REPORT ?= ../docs/evaluation.md
FIGURES ?= ../docs/img/eval
CARD ?= ../docs/dataset_card.md

.PHONY: lint test fmt bench data dataset train evaluate pipeline
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m black --check .
test:
	$(PYTHON) -m pytest
fmt:
	$(PYTHON) -m ruff check --fix .
	$(PYTHON) -m black .
# Inference latency benchmark (NFR-4): writes bench_results/inference_latency.json.
bench:
	$(PYTHON) -m pytest tests/bench -m bench -s

# Full pipeline on the synthetic dataset (ADR-0004). On the developer machine, replace `data` by a
# recording of real SITL runs (python -m ml build-dataset --redis-url ...).
data:
	$(PYTHON) ../scripts/make_labelled_dataset.py --out $(DATA)
dataset:
	$(PYTHON) -m ml build-dataset --messages $(DATA)/messages.jsonl.gz --labels $(DATA)/labels.jsonl \
		--out $(DATASET) --card $(CARD)
train:
	$(PYTHON) -m ml train --dataset $(DATASET) --out $(MODEL)
evaluate:
	$(PYTHON) -m ml evaluate --dataset $(DATASET) --model $(MODEL) --labels $(DATA)/labels.jsonl \
		--messages $(DATA)/messages.jsonl.gz --report $(REPORT) --figures $(FIGURES)
pipeline: data dataset train evaluate
