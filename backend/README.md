# Backend — Reconciling Tool

FastAPI + SQLCipher. Slice 1A.1 ships the skeleton: passphrase unlock, encrypted DB connection state, and a healthcheck endpoint.

## Setup

From the repo root:

```bash
make backend-setup
```

This creates `backend/.venv/` using `python3.12` and installs deps from `pyproject.toml`.

## Run

```bash
make backend     # boots uvicorn on 127.0.0.1:8000
```

Or directly:

```bash
cd backend && .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

## Endpoints (slice 1A.1)

- `GET /api/health` — `{ok: true, version: "0.1.0"}`. Frontend uses this to confirm reachability.
- `GET /api/auth/status` — `{locked: bool, db_exists: bool}`. Drives the frontend's passphrase-gate state.
- `POST /api/auth/unlock` — `{passphrase: str}` → `{ok: true, created: bool}`. Opens existing DB or creates a new one under the passphrase.
- `POST /api/auth/lock` — locks the DB connection (drops the in-memory passphrase). Useful for testing.

## Config

Environment variables (or `.env`):

- `RECON_DATA_DIR` — override the default app-data directory. Default on macOS: `~/Library/Application Support/FamilyOfficeRecon/`.
- `RECON_HOST`, `RECON_PORT` — backend bind address.
- `RECON_CORS_ORIGINS` — JSON list of origins allowed by CORS.

## What slice 1A.1 does NOT do

- No domain tables yet (cost_centers, accounts, transactions, etc.) — those land in slice 1A.2.
- No Alembic migrations yet — the schema is empty, so there's nothing to migrate. Alembic gets wired up in slice 1A.2 when the first migration is written.
- No CSV ingest, no grid, no rules. See `docs/architecture.md` §9 (Phase 1A in §9A, Phase 1B in §9B) for the full slice list.
