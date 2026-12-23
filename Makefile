.PHONY: help setup play slots test lint clean

PYTHON ?= python3.12
GAME ?= .venv/bin/tavern-ledger

help:
	@echo "Targets:"
	@echo "  setup   Create .venv and install project + dev dependencies"
	@echo "  play    Start a new deterministic game (seed 42)"
	@echo "  slots   List saved games"
	@echo "  test    Run pytest"
	@echo "  lint    Run Ruff"
	@echo "  clean   Remove caches and build artifacts"

setup:
	$(PYTHON) -m venv .venv
	.venv/bin/python -m pip install --upgrade pip
	.venv/bin/python -m pip install -e ".[dev]"

play:
	$(GAME) play --seed 42

slots:
	$(GAME) slots

test:
	.venv/bin/pytest

lint:
	.venv/bin/ruff check .

clean:
	rm -rf .pytest_cache .ruff_cache build dist *.egg-info
