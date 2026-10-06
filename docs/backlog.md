# Backlog

Small requests and deferred nice-to-haves, done in occasional **polish batches** rather than mid-slice (house rules, decision 2026-10-05). Phase work lives in `docs/architecture.md` §9–§11 and `docs/current-status.md`. Add new items at the bottom of the right section; delete an item when it ships and note it in `docs/changelog.md`.

## UX polish
- Group-by in the Workspace grid (architecture §4.6), and filter state persisted in the URL.
- Setup wizard's Categories step is read-only; allow add/rename there (full CRUD already lives in Settings → Categories).
- Reconciliation start-date default in the wizard is "first day of the current month"; revisit the anchor if the trainer prefers another.
- Historical import: offer the same amount styles (Debit/Credit columns) as the CSV import; today it has only a flip-sign toggle.

## Performance (only when real volume warrants it)
- Server-side AG Grid row model for more than 5k rows (the list endpoint already paginates; the grid loads up to 1000 client-side).
- `ANALYZE` on unlock so the planner picks the flag index on real data.
- Lazy-load the AG Grid bundle (~1.4 MB) or raise `build.chunkSizeWarningLimit`.

## Categorization
- Per-account scoping of the learned vendor map (architecture §3.1's optional `account_id`); it's global today.
- Two-tier AI pass (Haiku first, Sonnet when uncertain): architecture §14 #3.

## Code health
- `ruff` style cleanup (~470 findings, mostly `Optional[X]` → `X | None`, auto-fixable); do it as one isolated commit.
- Anonymized real sample files per bank in `backend/tests/` for sign-convention tests (see the verification ledger, item V7).
