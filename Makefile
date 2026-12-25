.DEFAULT_GOAL := all
.NOTPARALLEL:
.PHONY: all install install-test install-build run test lint check build clean

ifeq ($(OS),Windows_NT)
VENV_PYTHON := .venv/Scripts/python.exe
else
VENV_PYTHON := .venv/bin/python
endif

LINT_PATHS := main.py src tests

install: $(VENV_PYTHON)
	$(VENV_PYTHON) -m pip install --upgrade pip setuptools
	$(VENV_PYTHON) -m pip install -e .

install-test: $(VENV_PYTHON)
	$(VENV_PYTHON) -m pip install --upgrade pip setuptools
	$(VENV_PYTHON) -m pip install -e ".[test]"

install-build: $(VENV_PYTHON)
	$(VENV_PYTHON) -m pip install --upgrade pip setuptools
	$(VENV_PYTHON) -m pip install -e ".[build]"

$(VENV_PYTHON):
	python -m venv .venv

run: install
	$(VENV_PYTHON) main.py

# Offline checks: Ruff, Vulture and pytest with the CI coverage gate.
lint: install-test
	$(VENV_PYTHON) -m ruff check $(LINT_PATHS)
	$(VENV_PYTHON) -m ruff format --check $(LINT_PATHS)
	$(VENV_PYTHON) -m vulture $(LINT_PATHS) --min-confidence 80 --ignore-names cls

test: install-test
	$(VENV_PYTHON) -m pytest tests --cov=src --cov=main --cov-report=term-missing --cov-fail-under=95

check: lint test

# Plain `make`: every check first, then the build. A failed check stops make before it.
all: build

# Builds dist/PC_CLEANER.exe; never builds when a check fails.
build: check install-build
	$(VENV_PYTHON) -m PyInstaller --name PC_CLEANER --noconfirm --clean --onefile --uac-admin --copy-metadata pc-cleaner --add-data "src/cleanup_targets.json;src" main.py
	@echo Build ready: dist/PC_CLEANER.exe

clean:
	$(VENV_PYTHON) -c "import shutil; [shutil.rmtree(p, ignore_errors=True) for p in ('build', 'dist', '.pytest_cache', '.ruff_cache', 'htmlcov')]"
