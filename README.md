# Reconciling Tool

Family-office expense reconciliation tool. Local-first, single-machine. Phase 1A (the working app on Mac) and Phase 2 (reconciliation) are built; Phase 1B (Windows packaging and handoff) is next. See `docs/current-status.md` for where things stand.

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

## Windows

Same targets via PowerShell (no `make` needed). Prerequisites: Git, Python 3.12, Node 22+ (`winget install Git.Git Python.Python.3.12 OpenJS.NodeJS.LTS`); for packaging (slice 1B.2) also Rust (`Rustlang.Rustup`), the VS 2022 C++ Build Tools, and .NET Framework 3.5. Keep the repo out of OneDrive (e.g. `C:\code\`).

```powershell
.\dev.ps1 setup
.\dev.ps1 dev
```

The dev DB lives at `%APPDATA%\FamilyOfficeRecon\db.sqlite`.

## Other useful targets

| target | purpose |
|---|---|
| `make backend` | run just the backend |
| `make frontend` | run just the frontend |
| `make typecheck` | TS check + ruff lint (if installed) |
| `make test` | backend pytest suite |
| `make e2e` | browser end-to-end tests (Playwright) against a throwaway encrypted DB |
| `make reset-dev-db` | delete the local dev DB (next boot triggers the create-passphrase flow) |
| `make clean` | remove venv, node_modules, build artefacts |

On Windows, each is `.\dev.ps1 <target>` (e.g. `.\dev.ps1 test`).

## Layout

```
backend/        FastAPI app, SQLCipher integration, future Alembic migrations
frontend/       Vite + React + TypeScript
build/          MSI build inputs; build/seed.db lands here in slice 1B.1
docs/           house-rules, decisions, architecture, current-status
```

## Where the project is right now

See `docs/current-status.md` (one page: phase gates, verification owed, next steps). The slice-by-slice history is in `docs/changelog.md`.
