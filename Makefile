# Reconciling Tool — top-level dev script
#
# Slice 1.1 targets: `setup` (one-time), `dev` (boot both servers).
# See docs/architecture.md §9 for the full phase plan.

SHELL := /bin/bash
PYTHON ?= python3.12
BACKEND_DIR := backend
FRONTEND_DIR := frontend
VENV := $(BACKEND_DIR)/.venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip
UVICORN := $(VENV)/bin/uvicorn

.PHONY: help setup backend-setup frontend-setup dev backend frontend clean reset-dev-db typecheck test e2e

help:
	@echo "Reconciling Tool — make targets"
	@echo ""
	@echo "  setup           Install backend (venv + pip) and frontend (npm) deps"
	@echo "  dev             Run backend and frontend together (uses concurrent shells)"
	@echo "  backend         Run only the backend (uvicorn on :8000)"
	@echo "  frontend        Run only the frontend (vite on :5173)"
	@echo "  typecheck       Run frontend TS check + backend ruff lint"
	@echo "  test            Run backend pytest suite (adapter sign-convention + ingest)"
	@echo "  e2e             Run browser end-to-end tests (Playwright) on a throwaway DB"
	@echo "  reset-dev-db    Delete the local dev DB so the next boot triggers the create-passphrase flow"
	@echo "  clean           Remove venv, node_modules, build artefacts"
	@echo ""
	@echo "Slice 1.1 DoD: 'make dev' boots both servers, prompts for passphrase, opens an empty DB."

setup: backend-setup frontend-setup
	@echo ""
	@echo "Setup complete. Run 'make dev' to boot the app."

backend-setup:
	@command -v $(PYTHON) >/dev/null 2>&1 || { echo "ERROR: $(PYTHON) not found. Install Python 3.12 (brew install python@3.12)."; exit 1; }
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -e "$(BACKEND_DIR)[dev]"

frontend-setup:
	@command -v npm >/dev/null 2>&1 || { echo "ERROR: npm not found. Install Node.js."; exit 1; }
	cd $(FRONTEND_DIR) && npm install
	cd $(FRONTEND_DIR) && npx playwright install chromium

dev:
	@test -x $(UVICORN) || { echo "Backend venv missing. Run 'make setup' first."; exit 1; }
	@test -d $(FRONTEND_DIR)/node_modules || { echo "Frontend deps missing. Run 'make setup' first."; exit 1; }
	@echo "Starting backend on :8000 and frontend on :5173. Ctrl-C to stop both."
	@trap 'kill 0' INT TERM; \
	  ( cd $(BACKEND_DIR) && ../$(UVICORN) app.main:app --reload --host 127.0.0.1 --port 8000 ) & \
	  ( cd $(FRONTEND_DIR) && npm run dev -- --host 127.0.0.1 ) & \
	  wait

backend:
	cd $(BACKEND_DIR) && ../$(UVICORN) app.main:app --reload --host 127.0.0.1 --port 8000

frontend:
	cd $(FRONTEND_DIR) && npm run dev -- --host 127.0.0.1

typecheck:
	cd $(FRONTEND_DIR) && npx tsc --noEmit
	@command -v $(VENV)/bin/ruff >/dev/null 2>&1 && $(VENV)/bin/ruff check $(BACKEND_DIR) || echo "(ruff not installed; skip)"

test:
	@test -x $(VENV)/bin/pytest || { echo "pytest missing. Run 'make setup' (installs backend[dev])."; exit 1; }
	$(VENV)/bin/pytest -q $(BACKEND_DIR)/tests

# Browser end-to-end tests: Playwright boots its own backend (throwaway encrypted
# DB, port 8765) and Vite (port 5174), so a running `make dev` is unaffected.
# First time only: `cd frontend && npx playwright install chromium`.
e2e:
	@test -x $(UVICORN) || { echo "Backend venv missing. Run 'make setup' first."; exit 1; }
	cd $(FRONTEND_DIR) && npx playwright test

reset-dev-db:
	@DATA_DIR="$$HOME/Library/Application Support/FamilyOfficeRecon"; \
	  if [ -d "$$DATA_DIR" ]; then \
	    echo "Removing $$DATA_DIR"; \
	    rm -rf "$$DATA_DIR"; \
	  else \
	    echo "No dev DB found at $$DATA_DIR"; \
	  fi

clean:
	rm -rf $(VENV) $(BACKEND_DIR)/*.egg-info
	rm -rf $(FRONTEND_DIR)/node_modules $(FRONTEND_DIR)/dist
