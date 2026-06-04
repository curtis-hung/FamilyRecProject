"""Auth endpoints: passphrase unlock + status.

On unlock the backend:
1. Opens (or creates) the SQLCipher DB at settings.db_path.
2. Runs Alembic `upgrade head` so the schema is current.
3. Idempotently seeds sentinels, default people, and the starter category list.

Per `docs/architecture.md` §13.3 the first-launch rekey-from-seed flow ships
in slice 1B.2; for now this just creates a fresh DB on first unlock.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.db import WrongPassphrase, db_state
from app.migration_runner import run_migrations
from app.seed import seed_all

router = APIRouter(prefix="/api/auth", tags=["auth"])


class AuthStatus(BaseModel):
    locked: bool
    db_exists: bool


class UnlockRequest(BaseModel):
    passphrase: str = Field(min_length=1)


class UnlockResponse(BaseModel):
    ok: bool
    created: bool


@router.get("/status", response_model=AuthStatus)
def status() -> AuthStatus:
    return AuthStatus(
        locked=not db_state.is_unlocked(),
        db_exists=db_state.db_exists(),
    )


@router.post("/unlock", response_model=UnlockResponse)
def unlock(body: UnlockRequest) -> UnlockResponse:
    try:
        created = db_state.unlock(body.passphrase, create_if_missing=True)
    except WrongPassphrase as e:
        raise HTTPException(status_code=401, detail=str(e)) from e

    # Migrate + seed every unlock. Both are idempotent — Alembic skips applied
    # revisions; seed_all skips rows whose slugs already exist.
    run_migrations()
    with db_state.session() as s:
        seed_all(s)

    return UnlockResponse(ok=True, created=created)


@router.post("/lock", response_model=AuthStatus)
def lock() -> AuthStatus:
    db_state.lock()
    return AuthStatus(locked=True, db_exists=db_state.db_exists())
