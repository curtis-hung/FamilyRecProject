"""SQLCipher-backed SQLAlchemy engine + session management.

Architecture (docs/architecture.md §12):
- One process-wide encrypted connection. The passphrase is held only in process
  memory (in the open SQLAlchemy engine). Quitting the process evicts it.
- SQLite + SQLCipher is single-threaded by default. We use a StaticPool that
  hands out the same connection to every session, plus `check_same_thread=False`
  so FastAPI's thread pool can use it. SQLAlchemy serializes via session-level
  transactions; for a single-user local app this is fine.
- The engine is created lazily when /api/auth/unlock succeeds. Until then the
  module reports "locked" and every request that needs the DB raises
  DatabaseLocked.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import sqlcipher3
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings


class DatabaseLocked(Exception):
    """Raised when a request requires a DB connection that hasn't been unlocked."""


class WrongPassphrase(Exception):
    """Raised when the supplied passphrase doesn't open the existing DB."""


def _escape_passphrase(passphrase: str) -> str:
    """Escape single quotes for inclusion in a PRAGMA key statement.

    SQLCipher's PRAGMA key does not accept bound parameters, so we must
    interpolate the passphrase as a SQL literal and escape it manually.
    """
    return passphrase.replace("'", "''")


def _make_creator(db_path: Path, passphrase: str):
    """Return a sqlite3-compatible 'creator' for SQLAlchemy that opens an
    SQLCipher connection keyed with `passphrase`."""

    def creator():
        conn = sqlcipher3.connect(
            str(db_path),
            check_same_thread=False,
            isolation_level=None,
        )
        conn.execute(f"PRAGMA key = '{_escape_passphrase(passphrase)}'")
        return conn

    return creator


class _DBState:
    def __init__(self) -> None:
        self._engine: Optional[Engine] = None
        self._SessionLocal: Optional[sessionmaker[Session]] = None
        self._lock = threading.RLock()
        self._db_path: Optional[Path] = None
        # Held only in process memory while unlocked (same lifetime as the open
        # engine). Needed to ATTACH/rekey an encrypted copy — the seed.db export
        # (slice 1B.1) and the first-launch rekey (1B.2). Cleared on lock().
        self._passphrase: Optional[str] = None

    def is_unlocked(self) -> bool:
        with self._lock:
            return self._engine is not None

    def current_passphrase(self) -> Optional[str]:
        """The passphrase the DB was unlocked with, or None when locked."""
        with self._lock:
            return self._passphrase

    def db_exists(self, path: Optional[Path] = None) -> bool:
        return (path or settings.db_path).exists()

    def unlock(self, passphrase: str, *, create_if_missing: bool = True) -> bool:
        """Open the DB with the given passphrase. Returns True if the DB was
        newly created, False if it existed.
        """
        with self._lock:
            self._db_path = settings.db_path
            self._db_path.parent.mkdir(parents=True, exist_ok=True)

            db_existed = self._db_path.exists()
            if not db_existed and not create_if_missing:
                raise FileNotFoundError(f"DB does not exist at {self._db_path}")

            creator = _make_creator(self._db_path, passphrase)
            engine = create_engine(
                "sqlite://",
                creator=creator,
                poolclass=StaticPool,
                future=True,
            )

            # Verify the key by touching schema. On wrong key for an existing DB,
            # the first query raises "file is not a database".
            try:
                with engine.connect() as conn:
                    conn.exec_driver_sql("SELECT count(*) FROM sqlite_master")
            except Exception as e:
                engine.dispose()
                if db_existed:
                    raise WrongPassphrase("Incorrect passphrase for existing database") from e
                raise

            # Apply recommended pragmas on every checkout. `busy_timeout` makes a
            # momentarily-locked DB wait and retry (up to 5s) instead of raising
            # "database is locked" immediately — e.g. when the seed.db export's
            # read connection or a WAL checkpoint briefly contends with a write.
            @event.listens_for(engine, "connect")
            def _set_pragmas(dbapi_conn, _):
                dbapi_conn.execute("PRAGMA foreign_keys = ON")
                dbapi_conn.execute("PRAGMA journal_mode = WAL")
                dbapi_conn.execute("PRAGMA busy_timeout = 5000")

            # Ensure pragmas apply to the single pooled connection too.
            with engine.connect() as conn:
                conn.exec_driver_sql("PRAGMA foreign_keys = ON")
                conn.exec_driver_sql("PRAGMA journal_mode = WAL")
                conn.exec_driver_sql("PRAGMA busy_timeout = 5000")

            self._engine = engine
            self._SessionLocal = sessionmaker(
                bind=engine, autocommit=False, autoflush=False, future=True
            )
            self._passphrase = passphrase
            return not db_existed

    def lock(self) -> None:
        with self._lock:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
                self._SessionLocal = None
            self._passphrase = None

    @property
    def engine(self) -> Engine:
        with self._lock:
            if self._engine is None:
                raise DatabaseLocked("Database is locked. Call /api/auth/unlock first.")
            return self._engine

    @contextmanager
    def session(self) -> Iterator[Session]:
        with self._lock:
            if self._SessionLocal is None:
                raise DatabaseLocked("Database is locked. Call /api/auth/unlock first.")
            SessionLocal = self._SessionLocal
        s = SessionLocal()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()


db_state = _DBState()


def get_session() -> Iterator[Session]:
    """FastAPI dependency: yields a session, commits on success, rolls back on error."""
    if not db_state.is_unlocked():
        raise DatabaseLocked("Database is locked. Call /api/auth/unlock first.")
    with db_state.session() as s:
        yield s
