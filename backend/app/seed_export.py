"""Seal the working DB into the shippable ``build/seed.db`` (slice 1B.1 part 4,
docs/architecture.md §8.4).

The trainer's working DB at ``settings.db_path`` is the source of truth and is
left **untouched**. This produces a *slimmed* encrypted copy at the repo's
``build/seed.db`` (gitignored, still under the dev passphrase) that the Windows
installer bundles verbatim (slice 1B.2); the operator's first launch re-encrypts
it under their own passphrase.

Slimming (§8.4 / architecture line 740): the seed must carry the categorization
intelligence and canonical setup but **no transaction history or import
artifacts** — so it never leaks the household's raw transactions. We therefore
strip ``transactions`` / ``transaction_events`` / ``source_files`` (and the
transient ``dock_snoozes``) plus the synthetic "Historical (consolidated)"
account, and keep categories, cost centers, accounts, column mappings, rules +
recurring expectations, geography rules, the learned vendor map, settings, and
the secrets store (with the API key).

The copy is made with SQLCipher's ``sqlcipher_export`` from a dedicated read
connection (the app's pooled connection is untouched); the slim DELETEs then run
on the copy, followed by ``VACUUM`` to compact it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import sqlcipher3

from app.config import settings
from app.ingest.historical import SYNTHETIC_HISTORICAL_BANK

# Whole-table strips: no transaction history, no import artifacts, no transient
# dock state in the shipped seed.
SLIM_DELETE_TABLES = ("transaction_events", "transactions", "source_files", "dock_snoozes")

# Kept tables — reported back so the export UI can confirm what shipped.
KEEP_TABLES = (
    "categories",
    "cost_centers",
    "accounts",
    "csv_column_mappings",
    "categorization_objects",
    "geography_rules",
    "learned_vendor_map",
    "deposit_attribution_map",
    "settings",
    "secrets",
)


class SeedExportError(RuntimeError):
    """The seed export could not be produced."""


@dataclass
class ExportResult:
    path: str
    deleted: dict[str, int] = field(default_factory=dict)
    kept: dict[str, int] = field(default_factory=dict)


def default_seed_path() -> Path:
    """``<repo>/build/seed.db`` — resolved from this file's location so it's
    independent of the process working directory."""
    return Path(__file__).resolve().parents[2] / "build" / "seed.db"


def _esc(s: str) -> str:
    return s.replace("'", "''")


def _slim_connection(conn) -> dict[str, int]:
    """Run the slim DELETEs on an open DBAPI connection and return rows removed
    per table. No ``PRAGMA key`` here, so this is testable against plain sqlite."""
    cur = conn.cursor()
    cur.execute("PRAGMA foreign_keys = OFF")
    deleted: dict[str, int] = {}
    for tbl in SLIM_DELETE_TABLES:
        cur.execute(f"DELETE FROM {tbl}")
        deleted[tbl] = max(cur.rowcount, 0)
    cur.execute("DELETE FROM accounts WHERE bank = ?", (SYNTHETIC_HISTORICAL_BANK,))
    deleted["synthetic_historical_account"] = max(cur.rowcount, 0)
    return deleted


def _kept_counts(conn) -> dict[str, int]:
    cur = conn.cursor()
    out: dict[str, int] = {}
    for tbl in KEEP_TABLES:
        try:
            out[tbl] = cur.execute(f"SELECT count(*) FROM {tbl}").fetchone()[0]
        except Exception:
            out[tbl] = 0
    return out


def _remove_db_files(target: Path) -> None:
    for p in (target, target.with_name(target.name + "-wal"), target.with_name(target.name + "-shm")):
        if p.exists():
            p.unlink()


def export_seed_db(
    passphrase: str, *, source: Path | None = None, target: Path | None = None
) -> ExportResult:
    """Produce the slimmed ``build/seed.db`` from the working DB at `source`."""
    source = source or settings.db_path
    target = target or default_seed_path()
    if not source.exists():
        raise SeedExportError(f"Working database not found at {source}.")

    target.parent.mkdir(parents=True, exist_ok=True)
    _remove_db_files(target)
    esc = _esc(passphrase)

    # 1. Fully-keyed copy of the working DB via sqlcipher_export, from a dedicated
    #    read connection so the app's single pooled connection isn't disturbed.
    src = sqlcipher3.connect(str(source), isolation_level=None)
    try:
        src.execute(f"PRAGMA key = '{esc}'")
        src.execute("SELECT count(*) FROM sqlite_master")  # verifies the passphrase
        src.execute(f"ATTACH DATABASE '{_esc(str(target))}' AS seed KEY '{esc}'")
        src.execute("SELECT sqlcipher_export('seed')")
        src.execute("DETACH DATABASE seed")
    except Exception as e:
        _remove_db_files(target)
        raise SeedExportError(f"Could not copy the working database: {e}") from e
    finally:
        src.close()

    # 2. Slim + compact the copy.
    seed = sqlcipher3.connect(str(target), isolation_level=None)
    try:
        seed.execute(f"PRAGMA key = '{esc}'")
        deleted = _slim_connection(seed)
        kept = _kept_counts(seed)
        seed.execute("VACUUM")
    except Exception as e:
        seed.close()
        _remove_db_files(target)
        raise SeedExportError(f"Could not slim the seed copy: {e}") from e
    else:
        seed.close()

    return ExportResult(path=str(target), deleted=deleted, kept=kept)
