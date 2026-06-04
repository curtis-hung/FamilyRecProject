"""Alembic environment.

Always runs against the live SQLCipher engine held by app.db.db_state. The
caller must have already unlocked the DB (which constructs the engine) before
invoking Alembic — see app/migration_runner.py.
"""

from __future__ import annotations

from alembic import context

from app.db import db_state
from app.models import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    engine = db_state.engine
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=True,  # SQLite-safe schema changes
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
