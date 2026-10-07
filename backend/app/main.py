"""FastAPI entry point for the Reconciling Tool backend.

Slice 1.1 scope (per docs/architecture.md §9):
- Health endpoint so the frontend can confirm the backend is reachable.
- Auth endpoints for the passphrase unlock flow.
- Encrypted DB connection state managed in app/db.py.

No business tables exist yet — those come in slice 1.2.
"""

from __future__ import annotations

import logging
import traceback
from contextlib import asynccontextmanager
from datetime import datetime
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.accounts_api import router as accounts_router
from app.ai_api import router as ai_router
from app.auth import router as auth_router
from app.categories_api import router as categories_router
from app.config import settings
from app.cost_centers_api import router as cost_centers_router
from app.dashboards_api import router as dashboards_router
from app.db import DatabaseBusy, DatabaseLocked, db_state
from app.deposit_map_api import router as deposit_map_router
from app.dock_api import router as dock_router
from app.geography_api import router as geography_router
from app.historical_api import router as historical_router
from app.ingest_api import history_router as imports_history_router
from app.ingest_api import router as ingest_router
from app.learned_map_api import router as learned_map_router
from app.reconcile_api import router as reconcile_router
from app.rules_api import router as rules_router
from app.settings_api import router as settings_router
from app.transactions_api import router as transactions_router

logger = logging.getLogger("recon")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    logger.info("Backend starting. Data dir: %s", settings.data_dir)
    yield
    logger.info("Backend stopping. Locking DB.")
    db_state.lock()


app = FastAPI(
    title="Reconciling Tool API",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(cost_centers_router)
app.include_router(categories_router)
app.include_router(accounts_router)
app.include_router(ingest_router)
app.include_router(imports_history_router)
app.include_router(historical_router)
app.include_router(transactions_router)
app.include_router(rules_router)
app.include_router(geography_router)
app.include_router(dock_router)
app.include_router(dashboards_router)
app.include_router(learned_map_router)
app.include_router(deposit_map_router)
app.include_router(reconcile_router)
app.include_router(ai_router)
app.include_router(settings_router)


@app.exception_handler(DatabaseLocked)
async def database_locked_handler(request: Request, exc: DatabaseLocked) -> JSONResponse:
    """The DB can become locked mid-session (e.g. a dev `--reload` restart, or
    the user locked it in another tab). Return a clear 423 instead of a 500 so
    the client can prompt for the passphrase rather than showing a crash."""
    return JSONResponse(
        status_code=423,
        content={"detail": "Database is locked. Please unlock with your passphrase."},
    )


@app.exception_handler(DatabaseBusy)
async def database_busy_handler(request: Request, exc: DatabaseBusy) -> JSONResponse:
    """Requests take turns on the one DB connection (app/db.py). If an earlier
    one (a big import, a bulk AI run) held it past the wait limit, say so
    plainly with a 503 rather than a crash-looking 500."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log any unhandled error with its full traceback to a file next to the DB.

    A bare 500 is useless to a non-technical operator (and to debugging by
    terminal scrollback). We append the traceback + request path to
    ``<data_dir>/error.log`` so it can always be retrieved after the fact, and
    return the error type/message to the client so the UI can surface something
    more specific than "internal server error".
    """
    tb = traceback.format_exc()
    logger.error("Unhandled error on %s %s\n%s", request.method, request.url.path, tb)
    try:
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        with (settings.data_dir / "error.log").open("a") as f:
            f.write(f"\n===== {datetime.now().isoformat()} {request.method} {request.url.path} =====\n")
            f.write(tb)
    except Exception:  # never let logging failure mask the original error
        logger.exception("Failed to write error.log")
    return JSONResponse(
        status_code=500,
        content={"detail": f"{type(exc).__name__}: {exc}"},
    )


class HealthResponse(BaseModel):
    ok: bool
    version: str


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(ok=True, version="0.1.0")
