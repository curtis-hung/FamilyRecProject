# Current Status

Updated at the end of every working session.

## Phase

Phase 1A, slice 1A.2 — **complete**. Ready to begin slice 1A.3 (account management + CSV upload + Chase adapter).

## What's done

### Planning
- Project scope, constraints, and stack decisions agreed.
- House rules (`docs/house-rules.md`) — including the enumerated Claude API payload contract.
- Decision log up to date through 2026-06-04 (`docs/decisions.md`).
- Architecture document complete and approved 2026-06-04 (`docs/architecture.md`).

### Slice 1A.1 — Repo skeleton + encrypted DB
- FastAPI + React (Vite) scaffolding, top-level `Makefile`, `.gitignore`, `build/` skeleton.
- SQLCipher-encrypted SQLite at `~/Library/Application Support/FamilyOfficeRecon/db.sqlite`.
- Passphrase prompt UI; `/api/auth/status`, `/api/auth/unlock`, `/api/auth/lock`.
- Dev workflow: `make setup && make dev`; encrypted DB header verified random.

### Slice 1A.2 — Core tables + sentinels + setup wizard + starter categories
- **db.py refactored to SQLAlchemy** on top of SQLCipher (StaticPool + sqlcipher3 creator); session helper + FastAPI dependency.
- **Models** (`app/models.py`) for all Phase 1A tables: cost_centers, accounts, categories, source_files, csv_column_mappings, transactions (with `flag_color_effective` generated column), transaction_events, geography_rules, settings. `transaction_annotations` deliberately omitted per the architecture revision.
- **Alembic** wired up (`alembic.ini`, `migrations/env.py`, programmatic runner). Migration `0001_initial` creates all tables. Migration `0002_categories_sort_order` adds the manual ordering column.
- **Seed module** (`app/seed.py`) idempotently inserts the 3 sentinel cost centers, the sentinel `Uncategorized` category (`sort_order=0`), the 5 default people (Francis / Peggy / Curtis / Jarett / Joint), and the 10 starter categories with staggered sort_order 10..100.
- **`/unlock` runs `alembic upgrade head` + seed** on every unlock; both are no-ops once applied.
- **Cost centers CRUD** (`/api/cost-centers`): list, create, patch. Sentinels are read-only.
- **Categories CRUD** (`/api/categories`) with full lifecycle:
  - List includes `transaction_count` per row.
  - Create, patch (rename + activate/deactivate).
  - **`PUT /api/categories/reorder`** — bulk renumber from a supplied ordered list of ids.
  - **`DELETE /api/categories/{id}`** — blocked by default if any transaction still references the category (409 with count); pass `?cascade=true` to also delete the tagged transactions. Sentinels never deletable.
  - **`POST /api/categories/{from}/reassign-to/{to}`** — bulk-moves every transaction from source to target. Used for emptying the sentinel `Uncategorized` into a real category in one click, and for consolidating an old category's history before deleting it.
- **Settings & setup endpoints** (`/api/setup/status`, `/api/setup`): one atomic POST commits people, buildings, reconciliation_start_date, and the `setup_completed` flag.
- **Frontend setup wizard** (`SetupWizard.tsx`): 5-step flow with progress chips, back/next, error banner, atomic commit.
- **Frontend Categories panel** (`CategoriesPanel.tsx`):
  - Add via inline form, click-to-rename, activate/deactivate.
  - **Drag-and-drop reorder** via dnd-kit (mouse + keyboard accessible — Space to grab, arrows to move).
  - **"Reassign all" affordance** per row (when transaction_count > 0), with inline target picker. Available on the sentinel `Uncategorized` too.
  - **Delete button** with smart confirm: if transaction_count > 0 the dialog offers cascade-delete with explicit language about what gets removed; otherwise a simple "delete this?" prompt. Sentinels show no delete button.
- **App shell** detects unlock → setup-required → wizard, and once setup is committed renders a top-nav with Workspace + Categories tabs and a Lock button.
- DoD verified end-to-end through the Vite proxy across multiple sessions: unlock+migrate+seed, defaults seeded, setup commit, idempotency, CRUD round-trip, reorder, cascade-delete, bulk-reassign, sentinel protection (400 on rename/delete/reassign-into-inactive), lock+unlock round-trip, DB still encrypted on disk.

### Anthropic API key
- Configured locally (per user, 2026-06-04). Not yet exercised — slice 1A.8 will start consuming it.

## What's in progress

Nothing. Awaiting trainer to kick off Slice 1A.3.

## What's next

**Slice 1A.3 — Account management + CSV upload + column mapping + first ingestion adapter.** The first slice where real CSV data flows in. Per `docs/architecture.md` §9A:

- UI to add credit cards (name, bank, last4, optional default cost center).
- Drag-and-drop CSV upload; first-upload-of-a-header-signature prompts for column mapping, persisted per account.
- One-bank ingestion adapter (Chase recommended — Open Question #2).
- Sentinel-only categorizer behind the ingest — every fresh row lands in `Uncategorized` + `Unassigned-Personal` with red flags.
- **Import result toast + View-skipped panel** for dedupe visibility, per §2.
- Sign-convention unit test for the Chase adapter.

After 1A.3 the trainer can ingest a real Chase statement. Slice 1A.4 then lands the AG Grid — that's the inflection where the app becomes daily-usable.

## Known issues / open questions

These are non-blocking for slice 1A.3 but live in `docs/architecture.md` §14:

- **#2 First ingestion adapter bank** — recommend Chase. **Resolve at the start of slice 1A.3.**
- **#3 Anthropic model default** — recommend Sonnet 4.6. Resolve at slice 1A.8.
- **#9 MSI signing** — recommend click-through for Phase 1B. Resolve at slice 1B.2.
- Remaining open questions (#1, #4–#8) tied to later slices.

## Forward compatibility notes

- **Multi-project capability** is documented as a deferred future capability in `docs/architecture.md` §13.8 (decision log: 2026-06-04). No code change required now — `app/config.py` already derives paths from `data_dir`, which is the right factoring. Slice 1A.3+ should continue to access the DB path via `settings.db_path` and never hardcode a fixed location.

## Notes for next session

- The migration runner runs on every `/unlock`. If a future migration needs irreversible behavior, gate it explicitly — the current Alembic config has no protection against multiple unlocks running migrations in sequence (it's a no-op once applied, but worth keeping in mind for slice 1A.3's `csv_column_mappings` use).
- The grid (1A.4) will need the categories list available before render — the categories endpoint is already in place; just plug it into the AG Grid value-list editor.
- `build/seed.db` is still the canonical input for the Phase 1B MSI build. Only Track B (slice 1B.1) writes it.
- The setup wizard's "Categories" step is a read-only review — full CRUD lives in Settings → Categories. If you want add/rename to be available inside the wizard, that's a tiny change.
- The reconciliation_start_date default in the wizard is "first day of the current month" — adjust if the trainer prefers a different anchor.
