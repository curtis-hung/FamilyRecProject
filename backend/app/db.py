"""SQLCipher-backed SQLAlchemy engine + session management.

Architecture (docs/architecture.md §12):
- One process-wide encrypted connection. The passphrase is held only in process
  memory (in the open SQLAlchemy engine). Quitting the process evicts it.
- SQLite + SQLCipher is single-threaded by default. We use a StaticPool that
  hands out the same connection to every session, plus `check_same_thread=False`
  so FastAPI's thread pool can use it.
- Real transactions (decision 2026-10-07). The driver is opened with
  `isolation_level=None`, which on its own means *autocommit*: no BEGIN is ever
  sent, so each write is saved the moment it's flushed and a rollback can't undo
  it. A "begin" event listener sends BEGIN ourselves (SQLAlchemy's documented
  recipe for pysqlite), so a session's writes are all-or-nothing.
- One session at a time. Because every session shares the one connection, two
  open at once (two requests on FastAPI's thread pool) would collide — "cannot
  start a transaction within a transaction", or one request's rollback undoing
  the other's writes. So sessions take turns via a lock; a request waits up to
  `session_wait_seconds` for the previous one to finish, then gives up with
  DatabaseBusy. Never open a second session while holding one (it would wait
  on itself until the limit).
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


class DatabaseBusy(Exception):
    """Raised when another operation held the shared connection for longer than
    `session_wait_seconds` (e.g. a very long import or bulk AI run)."""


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
        # Pragmas are set here, on the raw connection, before SQLAlchemy ever
        # opens a transaction on it: inside a transaction SQLite silently
        # ignores `foreign_keys` and refuses to switch `journal_mode`.
        # `busy_timeout` makes a momentarily-locked DB wait and retry (up to 5s)
        # instead of raising "database is locked" immediately — e.g. when the
        # seed.db export's read connection or a WAL checkpoint briefly contends.
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA busy_timeout = 5000")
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
        # Whose turn it is on the shared connection (see module docstring). A
        # plain Lock, not an RLock: FastAPI may open a request's session on one
        # worker thread and close it on another, and only a plain Lock can be
        # released from a different thread than the one that acquired it.
        self._turn = threading.Lock()
        self.session_wait_seconds: float = 120.0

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

            # Send BEGIN whenever SQLAlchemy starts a transaction (the driver's
            # autocommit mode won't). COMMIT / ROLLBACK then really end it.
            @event.listens_for(engine, "begin")
            def _begin(conn):
                conn.exec_driver_sql("BEGIN")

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

            self._engine = engine
            self._SessionLocal = sessionmaker(
                bind=engine, autocommit=False, autoflush=False, future=True
            )
            self._passphrase = passphrase
            return not db_existed

    def lock(self) -> None:
        # Let an in-flight session finish (commit or roll back) before closing
        # the connection under it; past the wait limit, close anyway.
        got_turn = self._turn.acquire(timeout=self.session_wait_seconds)
        try:
            with self._lock:
                if self._engine is not None:
                    self._engine.dispose()
                    self._engine = None
                    self._SessionLocal = None
                self._passphrase = None
        finally:
            if got_turn:
                self._turn.release()

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Wait for our turn on the shared connection and hold it. `session()`
        uses this; so do the other users of the DB that don't go through a
        session (migrations, the seed.db export)."""
        if not self._turn.acquire(timeout=self.session_wait_seconds):
            raise DatabaseBusy(
                "The database is busy with another operation. Please try again in a moment."
            )
        try:
            yield
        finally:
            self._turn.release()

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
        with self.exclusive():
            with self._lock:
                if self._SessionLocal is None:  # locked while we waited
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
