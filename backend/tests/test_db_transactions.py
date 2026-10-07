"""Transaction behaviour of the real SQLCipher connection (app/db.py).

Unlike the rest of the suite (in-memory plain SQLite built from the models),
these tests open an encrypted DB file exactly the way the app does — through
``_DBState.unlock`` — because the bug they guard against lives in how that
connection is configured: with ``isolation_level=None`` the driver never sends
BEGIN, so every flushed write was committed on the spot and "roll back on
error" silently did nothing (found 2026-10-06; decision 2026-10-07).
"""

from __future__ import annotations

import threading

import pytest
import sqlcipher3
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.db import DatabaseBusy, _DBState, db_state, get_session
from app.models import Base, Category

PASSPHRASE = "test-passphrase"


@pytest.fixture
def state(tmp_path, monkeypatch) -> _DBState:
    """A fresh, unlocked encrypted DB in a temp dir, with the app's tables."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    st = _DBState()
    st.unlock(PASSPHRASE)
    Base.metadata.create_all(st.engine)
    yield st
    st.lock()


def _count_on_disk(tmp_path) -> int:
    """Count categories through a *separate* connection: only committed rows
    are visible from outside, so this shows what actually reached the file."""
    conn = sqlcipher3.connect(str(tmp_path / "db.sqlite"))
    try:
        conn.execute(f"PRAGMA key = '{PASSPHRASE}'")
        return conn.execute("SELECT count(*) FROM categories").fetchone()[0]
    finally:
        conn.close()


def _category(name: str) -> Category:
    return Category(name=name, slug=name.lower().replace(" ", "-"))


def test_error_rolls_back_flushed_rows(state, tmp_path):
    with pytest.raises(RuntimeError):
        with state.session() as s:
            s.add(_category("Half Done"))
            s.flush()  # the INSERT is sent to the DB here
            raise RuntimeError("something failed midway")

    with state.session() as s:
        assert s.scalar(select(func.count()).select_from(Category)) == 0
    assert _count_on_disk(tmp_path) == 0


def test_success_still_commits(state, tmp_path):
    with state.session() as s:
        s.add(_category("Kept"))
    assert _count_on_disk(tmp_path) == 1


def test_multi_row_operation_failing_midway_leaves_nothing(state, tmp_path):
    """The real-world shape of the bug: a loop of writes that fails partway."""
    with pytest.raises(ValueError):
        with state.session() as s:
            for i in range(5):
                if i == 3:
                    raise ValueError("bad row 3")
                s.add(_category(f"Row {i}"))
                s.flush()
    assert _count_on_disk(tmp_path) == 0


def test_http_error_from_endpoint_rolls_back(tmp_path, monkeypatch):
    """Through FastAPI's dependency machinery (`get_session`), which is how
    every endpoint gets its session: an HTTPException raised after a flush must
    undo the flushed write."""
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    db_state.unlock(PASSPHRASE)
    try:
        Base.metadata.create_all(db_state.engine)
        api = FastAPI()

        @api.post("/flush-then-fail")
        def flush_then_fail(s: Session = Depends(get_session)) -> None:
            s.add(_category("Should Vanish"))
            s.flush()
            raise HTTPException(status_code=400, detail="validation failed")

        @api.post("/ok")
        def ok(s: Session = Depends(get_session)) -> None:
            s.add(_category("Should Stay"))

        client = TestClient(api)
        assert client.post("/flush-then-fail").status_code == 400
        assert _count_on_disk(tmp_path) == 0
        assert client.post("/ok").status_code == 200
        assert _count_on_disk(tmp_path) == 1
    finally:
        db_state.lock()


def test_concurrent_sessions_take_turns(state, tmp_path):
    """FastAPI runs sync endpoints on a thread pool, and every session shares
    the one SQLCipher connection. Now that sessions open a real transaction,
    two at once would collide ("cannot start a transaction within a
    transaction") or mix their writes — so sessions must take turns."""
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for j in range(10):
                with state.session() as s:
                    s.add(_category(f"T{n} {j}"))
                    s.flush()
                    s.execute(text("SELECT count(*) FROM categories")).scalar()
        except BaseException as e:  # noqa: BLE001 — collect for the assert
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert _count_on_disk(tmp_path) == 60


def test_second_session_waits_for_the_first(state):
    first_open = threading.Event()
    release_first = threading.Event()
    second_entered = threading.Event()

    def first() -> None:
        with state.session() as s:
            s.add(_category("First"))
            s.flush()
            first_open.set()
            release_first.wait(5)

    def second() -> None:
        with state.session():
            second_entered.set()

    t1 = threading.Thread(target=first)
    t1.start()
    assert first_open.wait(5)
    t2 = threading.Thread(target=second)
    t2.start()
    assert not second_entered.wait(0.3)  # blocked while the first is open
    release_first.set()
    t1.join(5)
    t2.join(5)
    assert second_entered.is_set()


def test_gives_up_with_database_busy_after_the_wait_limit(state, monkeypatch):
    monkeypatch.setattr(state, "session_wait_seconds", 0.1)
    holding = threading.Event()
    done = threading.Event()

    def holder() -> None:
        with state.session():
            holding.set()
            done.wait(5)

    t = threading.Thread(target=holder)
    t.start()
    try:
        assert holding.wait(5)
        with pytest.raises(DatabaseBusy):
            with state.session():
                pass
    finally:
        done.set()
        t.join(5)


def test_migrations_and_seed_export_on_real_sqlcipher(tmp_path, monkeypatch):
    """The unlock path end to end on an encrypted file: Alembic migrations (now
    inside real transactions), seeding, a write, then the seed.db export."""
    from app.migration_runner import run_migrations
    from app.seed import seed_all
    from app.seed_export import export_seed_db

    monkeypatch.setattr(settings, "data_dir", tmp_path)
    db_state.unlock(PASSPHRASE)
    try:
        run_migrations()
        with db_state.session() as s:
            seed_all(s)
        with db_state.session() as s:
            s.add(_category("Exported Category"))
        target = tmp_path / "seed.db"
        result = export_seed_db(PASSPHRASE, target=target)
        assert result.kept["categories"] >= 1
    finally:
        db_state.lock()

    # Migrations were committed: reopening the file shows the schema at head.
    conn = sqlcipher3.connect(str(tmp_path / "db.sqlite"))
    try:
        conn.execute(f"PRAGMA key = '{PASSPHRASE}'")
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    finally:
        conn.close()

    seed = sqlcipher3.connect(str(target))
    try:
        seed.execute(f"PRAGMA key = '{PASSPHRASE}'")
        names = {r[0] for r in seed.execute("SELECT name FROM categories")}
        assert "Exported Category" in names
        assert seed.execute("SELECT count(*) FROM transactions").fetchone()[0] == 0
    finally:
        seed.close()
