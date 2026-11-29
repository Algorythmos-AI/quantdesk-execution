# quantdesk-execution. Python repos share one venv at ../.venv (brief rule 7); CI passes VENV=.venv.
VENV ?= ../.venv
BIN := $(VENV)/bin
PY := $(BIN)/python
IMAGE ?= quantdesk-execution:local
CORE_SHA := $(shell cat core.pin)

.PHONY: ci bootstrap lint format typecheck test contracts contracts-write doubles hosts docker lock red-green

ci: lint typecheck test contracts doubles hosts

bootstrap:
	uv pip install --python $(PY) --require-hashes -r requirements-dev.txt
	uv pip install --python $(PY) --no-deps "quantdesk-core @ git+https://github.com/Algorythmos-AI/quantdesk-core@$(CORE_SHA)"

lint:
	$(BIN)/ruff check src scripts tests
	$(BIN)/ruff format --check src scripts tests

format:
	$(BIN)/ruff format src scripts tests
	$(BIN)/ruff check --fix src scripts tests

typecheck:
	$(BIN)/mypy

test:
	$(BIN)/pytest

contracts:
	$(PY) scripts/contracts_hash.py --check contracts
	$(PY) scripts/check_core_pin.py

contracts-write:
	$(PY) scripts/contracts_hash.py --write contracts

doubles:
	$(PY) scripts/check_no_test_doubles.py src/quantdesk_execution

hosts:
	$(PY) scripts/check_no_paper_host.py src docs README.md

# Re-runs the red/green proof: each guard is broken in a scratch copy, its named test must fail, then pass again.
red-green:
	$(PY) scripts/red_green.py

docker:
	docker build -t $(IMAGE) .

lock:
	uv pip compile requirements.in --generate-hashes --universal --python-version 3.12 -o requirements.txt
	uv pip compile requirements-dev.in --generate-hashes --universal --python-version 3.12 -o requirements-dev.txt
	uv pip compile requirements-mutation.in --generate-hashes --universal --python-version 3.12 -o requirements-mutation.txt
