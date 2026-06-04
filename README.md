# Reconciling Tool

Family-office expense reconciliation tool. Local-first, single-machine. Currently in Phase 1A (slice 1A.1) — see `docs/current-status.md`. Phase 1A is the working app on Mac; Phase 1B (Windows distribution) follows after Phase 1A has been lived in on real data.

Read `docs/architecture.md` for the system design and `docs/house-rules.md` for the non-negotiables.

## Prerequisites

- macOS (dev) — Windows is the production target (slice 1B.2).
- Python 3.12 (`brew install python@3.12`)
- Node 22+ and npm (`brew install node`)

## First-time setup

```bash
make setup
```

This creates `backend/.venv/` and installs Python deps via pip; runs `npm install` in `frontend/`.

## Run the dev app

```bash
make dev
```

Boots:
- Backend on `http://127.0.0.1:8000` (FastAPI + SQLCipher)
- Frontend on `http://127.0.0.1:5173` (Vite + React)

Open `http://127.0.0.1:5173` in a browser. On first run, the app prompts you to set a passphrase — this creates a fresh SQLCipher-encrypted database at:

```
~/Library/Application Support/FamilyOfficeRecon/db.sqlite
```

Subsequent runs prompt for the same passphrase to unlock the existing DB.

## Other useful targets

| target | purpose |
|---|---|
| `make backend` | run just the backend |
| `make frontend` | run just the frontend |
| `make typecheck` | TS check + ruff lint (if installed) |
| `make reset-dev-db` | delete the local dev DB (next boot triggers the create-passphrase flow) |
| `make clean` | remove venv, node_modules, build artefacts |

## Layout

```
backend/        FastAPI app, SQLCipher integration, future Alembic migrations
frontend/       Vite + React + TypeScript
build/          MSI build inputs; build/seed.db lands here in slice 1B.1
docs/           house-rules, decisions, architecture, current-status
```

## Where the project is right now

Slice 1A.1 just lays the foundation: encrypted DB, passphrase unlock, two servers wired together. There are no domain tables, no transactions, no rules yet. Those come in slice 1A.2 onward. See `docs/architecture.md` §9 (split into §9A Phase 1A and §9B Phase 1B) for the full slice list and `docs/current-status.md` for what's next.
