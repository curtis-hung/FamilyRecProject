"""FastAPI entry point for the Reconciling Tool backend.

Slice 1.1 scope (per docs/architecture.md §9):
- Health endpoint so the frontend can confirm the backend is reachable.
- Auth endpoints for the passphrase unlock flow.
- Encrypted DB connection state managed in app/db.py.

No business tables exist yet — those come in slice 1.2.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app.accounts_api import router as accounts_router
from app.auth import router as auth_router
from app.categories_api import router as categories_router
from app.config import settings
from app.cost_centers_api import router as cost_centers_router
from app.db import db_state
from app.ingest_api import router as ingest_router
from app.settings_api import router as settings_router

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
app.include_router(settings_router)


class HealthResponse(BaseModel):
    ok: bool
    version: str


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(ok=True, version="0.1.0")
