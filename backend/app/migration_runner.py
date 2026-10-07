"""Programmatic Alembic runner.

Called by /api/auth/unlock after the engine is constructed. Runs `alembic
upgrade head` against the live SQLCipher engine (env.py picks it up from
db_state).
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from app.db import db_state


def run_migrations() -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "migrations"))
    # Hold the shared connection for the whole upgrade so no request's session
    # can start a transaction on it mid-migration (decision 2026-10-07).
    with db_state.exclusive():
        command.upgrade(cfg, "head")
