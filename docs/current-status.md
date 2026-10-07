# Current Status

**One page, updated at the end of every session** (house rules). What was built and when: `docs/changelog.md`. Why: `docs/decisions.md` (start with its index).

_Last updated: 2026-10-07._

## Phase

**Built:** Phase 1A (Mac app, slices 1A.1–1A.11), slice 1B.1 (historical import + `seed.db` export), and Phase 2 reconciliation (chunks A–C, slices 2.1–2.9). **Next build phase:** 1B.2 packaging, which is blocked on a Windows machine. Bank feeds (Phase 3) start after handoff.

### Phase gates

Nothing is marked approved unless the trainer said so. Record the date when they do.

| Gate | Status | Date |
|---|---|---|
| Phase 1A feature-complete | Built (`bea935e`) | 2026-06-21 |
| Phase 2 started ahead of 1B.2 | Approved by trainer | 2026-06-21 |
| Phase 2 (reconciliation) feature-complete | Built (C4 `bc6657a`); **trainer sign-off not yet recorded** | 2026-07-23 |
| Phase 1A live-in (several weeks on real data, no intervention) | **Open**: in progress | — |
| Windows environment ready (Rust/Tauri, Python/PyInstaller, Wix) | **Open**: trainer task | — |
| 1B.2 → 1B.3 → handoff | Not started (needs the two gates above) | — |
| Phase 3 (bank feeds) may start | Not before handoff + one full monthly reconciliation by the operator | — |

## In progress

- Session 2026-10-07: **bug fix**, real database transactions (a failed request used to leave partial writes behind) + sessions take turns on the one connection. See the changelog and decisions of that date.
- Session 2026-10-05: project-management restructure, the **amount-style** sign fix, browser end-to-end tests (`make e2e`), and the Phase 3 plan audit. See the changelog and decisions of that date.

## Verification owed (the ledger)

Click-throughs the trainer still owes. **Gate (house rules): no new feature slice while more than 5 are open.** Tick off any you've already done in real use; the `e2e` column shows what the automated browser tests already cover.

| # | Area (slices) | What to click through | e2e covers |
|---|---|---|---|
| V1 | Workspace grid (1A.4, 1A.7, 1A.10) | Inline + bulk edit, Why panel, confirm, bulk Ask AI, flag-dock overdue/snooze/entity filter | Imported rows show with correct signs (edits not yet) |
| V2 | Rules tab (1A.5, 1A.8, 1A.10) | Create recurring / one-off / location rules, live "test against last 50", Re-run rules | — |
| V3 | Accounts + import history (1A.6) | Coverage timeline gaps, delete an import | Import with mapping form (accounts tab itself not yet) |
| V4 | Dashboards (1A.11 + 2026-07 polish) | Building tally vs manual sum, person stacked bar, custom range | Building tally after tagging |
| V5 | Historical tab (1B.1) | Steps 1–4 on the real workbook; open the exported `seed.db` | — |
| V6 | Reconcile tab (Phase 2 A–C) | Central import, attribute queue, run + coverage gate, write-off, split a deposit + undo | Central import → auto-attribution → run via coverage gate → report |
| V7 | Import amount styles (2026-10-05) | Import one real file per bank/card the family uses; check charges show red | Reversed-sign warning → fix → import; undo & re-map |

## Next (in order)

1. **Trainer:** work the verification ledger down to ≤ 5 (real use counts), and add one anonymized real sample file per bank to `backend/tests/` for sign tests.
2. **Trainer:** stand up the Windows environment.
3. **Spike before planning 1B.2:** a throwaway PyInstaller build of the backend with `sqlcipher3` (the riskiest packaging piece; can be tried on Mac first), then a minimal Tauri shell.
4. **1B.2 → 1B.3** (architecture §9B), then handoff. Live-in continues throughout as the gate.
5. **Phase 3** after handoff: slice 3.0 kickoff spike (architecture §11).

## Known issues / open questions

- **1B.2 can't be built on this Mac** (no Rust/Tauri/PyInstaller/Wix; the MSI needs Windows).
- **§13.5 training-update flow** (`seed_rules_pack.json`, Verification step 14) is unbuilt. It's part of 1B, but whether v1 needs it is still open.
- **MSI signing** (architecture §14 #9): recommend click-through for 1B; resolve at 1B.2.
- **Lint:** `ruff` reports ~470 findings, nearly all style (`Optional[X]` → `X | None`, FastAPI `Depends` defaults). Non-blocking; a cleanup is in the backlog.
- **The repo lives on the iCloud-synced Desktop.** macOS has offloaded ("dataless") files inside `frontend/node_modules`, so builds and searches stall while files re-download; a first `tsc` took ~10 minutes on 2026-10-05. iCloud syncing `.git` and `node_modules` also risks repo corruption. **Recommend moving the project out of Desktop/Documents** (e.g. `~/code/`) or turning off "Optimize Mac Storage". This is the trainer's call; nothing in the app depends on the path.
- **`best_effort_merchant`** returns the whole primary description column for single-column statements (the location parser works around it; decision 2026-07-21). Left as is because it feeds learned-map keys.

## Notes for next session

- Run `make test` (pytest), `make typecheck`, `cd frontend && npx vite build`, and `make e2e` before calling a change done.
- Migrations run to **`0017`**. A new migration must also be mirrored on the models (the test schema is built from them).
- **One DB session at a time** (decision 2026-10-07): never open a second session inside a request; non-session engine use goes in `db_state.exclusive()`.
- **One edit path:** every transaction edit goes through the manual-override endpoints (`PATCH /api/transactions/{id}`, `/bulk`, `/confirm`); they stamp green, write audit events, and teach the learned map.
- `make dev` uses `--reload`; editing backend files locks the DB, and the UI re-prompts for the passphrase (expected).
- Durable technical notes (cascade order, dedupe salting, seed export, etc.) now live at the bottom of `docs/changelog.md`.
