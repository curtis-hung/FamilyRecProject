# Current Status

Updated at the end of every working session.

## Phase

Phase 1A, slice 1A.3 — **complete**. Ready to begin slice 1A.4 (the AG Grid MVP — the inflection where the app becomes daily-usable).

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

### Slice 1A.3 — Account management + CSV upload + column mapping + first ingestion adapter (Bank of America)
- **Ingestion layer** (`app/ingest/`): a clean adapter abstraction so adding a bank never touches downstream code.
  - `normalize.py` — bank-agnostic helpers: description normalization, signed-cents amount parsing (handles `$`, commas, `()` accounting negatives, `+/-`), multi-format date parsing, best-effort merchant, SHA-1 dedupe key (`account_id, posted_date, amount_cents, description_normalized`), and the SHA-256 header signature.
  - `adapters/base.py` + `adapters/bofa.py` + `adapters/__init__.py` — `IngestAdapter` base, the **Bank of America** adapter, and an explicit registry (only listed adapters are registered, per §2.3). BofA sign convention is identity (charges already negative); `flip_sign` is the one knob a future bank like Amex flips.
  - `service.py` — orchestration: robust CSV parse (BOM/blank/ragged rows) → normalize → **sentinel-tag every row** (`Uncategorized` + `Unassigned-Personal`, both red, `*_source = 'sentinel'`) → dedupe against existing + in-batch keys → insert → record `source_files` + persist the column mapping. Unparseable rows become **errors** (never silently dropped); duplicates become **skipped** with verbatim detail; `force_keys` writes a salted-key duplicate for the "Force-import as new" path.
- **Accounts CRUD** (`/api/accounts`): list (with `transaction_count`), create, patch credit cards (display name, bank, last4, optional default cost center — the soft prior, validated non-sentinel). `GET /api/accounts/banks` lists registered ingestion banks for the form.
- **Import API** (`/api/accounts/{id}/imports`): `…/preview` (headers, sample rows, saved-or-suggested mapping, header signature) and the import endpoint (counts + skipped rows + imported preview + error rows + `mapping_saved`). CSV uploaded as a JSON string (no multipart dep). Same-signature re-uploads auto-apply the saved mapping.
- **Frontend**: new **Accounts** tab (add/list cards, inline default-cost-center, activate/deactivate) and **Import** tab (drag-and-drop or browse → preview → column-mapping form with multi-column description + sample preview + "remember this mapping" → **import result toast** "Imported X new rows; Y skipped as duplicates" → **View imported** (signed amounts, red=out/green=in) / **View skipped** with per-row **Force-import as new** / error list). `formatCents` shared helper.
- **Tests** (`backend/tests/`): `test_bofa_adapter.py` (sign-convention: charges negative, credits positive; amount edge cases; suggested mapping) and `test_ingest.py` (CSV robustness, sentinel tagging, re-import no-op, force-import, in-file dedupe, error rows). New `make test` target; `make setup` now installs `backend[dev]`.
- **Verified end-to-end** against the real SQLCipher stack (TestClient on a temp DB): unlock+migrate+seed, add BofA card, preview, import (3 imported / 1 error), re-upload (0 imported / 3 skipped, saved mapping auto-applied), force one row (account count → 4, all Uncategorized). Frontend `tsc --noEmit` clean; 10/10 pytest green.

### Slice 1A.3 follow-ups (2026-06-05, in response to trainer feedback)
- **Dedupe now allows legitimate duplicate charges** (e.g. two equal subway fares same day). The dedupe key gained a discriminator: the bank **reference number** when present (column mapping has a new optional `reference` field; BofA "Reference Number" auto-suggested and shown in the mapping UI), else an in-file occurrence index. Re-imports still fully dedupe. Refines architecture §2; decision logged. (Behavior-changing: see the reset note below.)
- **Account editing + deletion + reordering**: inline-edit name / bank / last 4 / default cost center; **delete** (blocked at 409 if the card has transactions unless cascade — also cleans the card's `source_files` + `csv_column_mappings`); **drag-and-drop reorder** (new `accounts.sort_order` via **migration 0003**, `PUT /api/accounts/reorder`).
- **Reusable list primitives**: `frontend/src/components/common/SortableList.tsx` (`SortableList`/`SortableRow`/`DragHandle`) and `confirmDelete.ts` (`confirmCascadeDelete`). `CategoriesPanel` refactored onto them; `AccountsPanel` uses them. Future list panels should too (decision logged).
- Re-verified: 11/11 pytest, `tsc --noEmit` clean, `vite build` clean, and an API-level e2e for reorder / edit / delete-blocked-then-cascade / empty-delete / subway-duplicate-imports-2.

### Anthropic API key
- Configured locally (per user, 2026-06-04). Not yet exercised — slice 1A.8 will start consuming it.

## What's in progress

Nothing. Slice 1A.3 is done. The trainer should upload a **real BofA credit-card statement** to confirm the live flow (the first thing to eyeball: charges show as negative). Awaiting kickoff of slice 1A.4.

## What's next

**Slice 1A.4 — The transactions grid (MVP).** Per `docs/architecture.md` §9A / §4:

- AG Grid Community with all columns from §4.2; inline-editable Category + Cost-center via the manual-override backend path.
- Multi-row selection + bulk-apply toolbar (without the "save as rule" coupling yet).
- Per-column filters with the default "yellow & red only" view; server-side pagination above 5k rows.
- Backend list endpoint with filter params (the categories endpoint is already in place for the dropdowns).
- Flag dock skeleton (transaction-level entries only).
- Make the **View-skipped panel navigable from the grid's import-history view** (1A.3 shipped it as part of the import result; 1A.4 persists it as a revisitable surface).

The rows are already there to render — every imported transaction is sentinel-tagged red, which is exactly the daily-review queue the grid defaults to.

## Known issues / open questions

These are non-blocking and live in `docs/architecture.md` §14:

- **#2 First ingestion adapter bank** — **RESOLVED 2026-06-05 → Bank of America** (see `docs/decisions.md`). Diverged from the doc's Chase recommendation per trainer's available data.
- **#3 Anthropic model default** — recommend Sonnet 4.6. Resolve at slice 1A.8.
- **#9 MSI signing** — recommend click-through for Phase 1B. Resolve at slice 1B.2.
- Remaining open questions (#1, #4–#8) tied to later slices.

## Forward compatibility notes

- **Multi-project capability** is documented as a deferred future capability in `docs/architecture.md` §13.8 (decision log: 2026-06-04). No code change required now — `app/config.py` already derives paths from `data_dir`, which is the right factoring. Slice 1A.3+ should continue to access the DB path via `settings.db_path` and never hardcode a fixed location.

## Notes for next session

- The migration runner runs on every `/unlock`. If a future migration needs irreversible behavior, gate it explicitly — the current Alembic config has no protection against multiple unlocks running migrations in sequence (it's a no-op once applied).
- **Migration 0003** (accounts.sort_order) is the only new table change in 1A.3; everything else came from `0001`. The grid slice needs no new tables, just a list endpoint over `transactions`.
- **Dedupe key formula changed mid-1A.3** (added the reference/occurrence discriminator). If a real BofA file was imported *before* this change, re-importing it now would duplicate (old vs new hashes differ). Before importing real data fresh, run `make reset-dev-db` to start clean. No production data exists yet, so this is a dev-only concern.
- **Reusable list pattern**: new list panels should use `components/common/SortableList` + `confirmCascadeDelete` and expose a backend `PUT …/reorder` + a `sort_order` column, rather than re-implementing drag/delete.
- The grid (1A.4) will need the categories list available before render — the categories endpoint is already in place; just plug it into the AG Grid value-list editor.
- **BofA `Address` is preserved inside `description_raw`** (the suggested mapping joins `Payee` + `Address`). The location parser (1A.7) reads it back out; nothing parses `location_city`/`location_state` yet — they're `NULL` on every imported row for now.
- **Force-import** salts a duplicate's dedupe key as `…:forced:{source_file_id}:{row_index}` so the UNIQUE constraint holds. Re-forcing the same file always creates a fresh copy (each upload is a new `source_file`), which matches the explicit "import as new" intent.
- The frontend keeps the uploaded file's text in memory so "Force-import as new" re-submits without re-reading the file. If 1A.4 moves upload into the grid surface, preserve that.
- `httpx` is now in the venv (it's already in `backend[dev]`) because Starlette's `TestClient` needs it; `make setup` installs the dev extras.
- `build/seed.db` is still the canonical input for the Phase 1B MSI build. Only Track B (slice 1B.1) writes it.
- The setup wizard's "Categories" step is a read-only review — full CRUD lives in Settings → Categories. If you want add/rename to be available inside the wizard, that's a tiny change.
- The reconciliation_start_date default in the wizard is "first day of the current month" — adjust if the trainer prefers a different anchor.
