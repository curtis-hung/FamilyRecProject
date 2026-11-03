# Current Status

**One page, updated at the end of every session** (house rules). What was built and when: `docs/changelog.md`. Why: `docs/decisions.md` (start with its index).

_Last updated: 2026-10-07._

## Phase

**Built:** Phase 1A (Mac app, slices 1A.1–1A.11), slice 1B.1 (historical import + `seed.db` export), and Phase 2 reconciliation (chunks A–C, slices 2.1–2.9). **Next build phase:** 1B.2 packaging; the Windows machine is now set up (2026-10-06), so it waits only on live-in. Bank feeds (Phase 3) start after handoff.

### Phase gates

Nothing is marked approved unless the trainer said so. Record the date when they do.

| Gate | Status | Date |
|---|---|---|
| Phase 1A feature-complete | Built (`bea935e`) | 2026-06-21 |
| Phase 2 started ahead of 1B.2 | Approved by trainer | 2026-06-21 |
| Phase 2 (reconciliation) feature-complete | Built (C4 `bc6657a`); **trainer sign-off not yet recorded** | 2026-07-23 |
| Phase 1A live-in (several weeks on real data, no intervention) | **Open**: in progress | — |
| Windows environment ready (Rust/Tauri, Python/PyInstaller, Wix) | **Done**: toolchain installed + verified on Windows 10 (`C:\code\FamilyRecProject`); all tests pass there | 2026-10-06 |
| 1B.2 → 1B.3 → handoff | Not started (needs the two gates above) | — |
| Phase 3 (bank feeds) may start | Not before handoff + one full monthly reconciliation by the operator | — |

## In progress

- Session 2026-10-08: **UI overhaul** (trainer-approved batches 1, 3, 4). Part 1 (PR): Dashboards side by side + search, balances in words, Import tab with 💳/🏦 switch (bank import left Reconcile), searchable/scrolling review queues, reconciliation runs redesigned (presets, tiles, side panel, write-off dialog). Part 2 (PR): app-wide streamlining — in-app confirms everywhere, consistent controls/widths, imports listed once (Import tab), one Workspace view control, small fixes.
- Session 2026-10-07: **Reimbursement account's other activity** (transfers, card payments, interest): "In totals" category switch (migration 0019), account-scoped rules first, "Not a reimbursement…" + **Money out to review** on the Reconcile tab. Needs the trainer's click-through (V9). Also: split editor opens under its deposit. PR #2.
- Session 2026-10-07: **bug fix**, real database transactions (a failed request used to leave partial writes behind) + sessions take turns on the one connection. See the changelog and decisions of that date.
- Session 2026-10-06 (later): **Fix mapping after import** built (Accounts tab; migration 0018), verified on real data (V8 closed 2026-10-07). PR #1. See the changelog and decision of that date.
- Session 2026-10-06: Windows dev environment stood up; `dev.ps1` (Windows twin of the Makefile); e2e launcher made cross-platform. See the changelog.
- Session 2026-10-05: project-management restructure, the **amount-style** sign fix, browser end-to-end tests (`make e2e`), and the Phase 3 plan audit. See the changelog and decisions of that date.

## Verification owed (the ledger)

Click-throughs the trainer still owes. **Gate (house rules): no new feature slice while more than 5 are open.** Tick off any you've already done in real use; the `e2e` column shows what the automated browser tests already cover.

| # | Area (slices) | What to click through | e2e covers |
|---|---|---|---|
| V1 | Workspace grid (1A.4, 1A.7, 1A.10) | Inline + bulk edit, Why panel, confirm, bulk Ask AI, flag-dock overdue/snooze/entity filter | Imported rows show with correct signs (edits not yet) |
| V5 | Historical tab (1B.1) | Steps 1–4 on the real workbook; open the exported `seed.db` | — |
| V6 | Reconcile tab (Phase 2 A–C; redesigned 2026-10-08) | Bank statement via **Import → 🏦**, queue search/sort, run "Next unreconciled" + coverage gate, write-off dialog (partial amount) + undo in the side panel, split a deposit + undo; Dashboards side by side | Bank import → auto-attribution → custom-window run via coverage gate → report → partial write-off → undo |
| V9 | Reimbursement account's other activity (2026-10-07) | On real data: tag card payments / transfers with rules from **Money out to review**, interest + transfers via **Not a reimbursement…**; check building balances and person spend don't move | Card payments → Transfer via a rule, interest → not a reimbursement, totals unchanged |

**Closed:** V7 import amount styles (trainer confirmed real files import with correct signs, 2026-10-06). V3 accounts + import history (trainer confirmed 2026-10-06; delete needs a regular browser — the in-app preview pane auto-cancels `window.confirm`). V8 fix mapping (trainer confirmed on the real Cap1 file, 2026-10-07). V2 rules tab (trainer confirmed 2026-10-07). V4 dashboards (trainer confirmed 2026-10-07).

## Next (in order)

1. **Trainer:** work the verification ledger down to ≤ 5 (real use counts), and add one anonymized real sample file per bank to `backend/tests/` for sign tests.
2. ~~**Trainer:** stand up the Windows environment.~~ Done 2026-10-06; the repo is on GitHub (`curtis-hung/FamilyRecProject`), and work lands through pull requests.
3. **Spike before planning 1B.2:** a throwaway PyInstaller build of the backend with `sqlcipher3` (the riskiest packaging piece; can be tried on Mac first), then a minimal Tauri shell.
4. **1B.2 → 1B.3** (architecture §9B), then handoff. Live-in continues throughout as the gate.
5. **Phase 3** after handoff: slice 3.0 kickoff spike (architecture §11).

## Known issues / open questions

- **1B.2 is built on the Windows machine** (`C:\code\FamilyRecProject`, `.\dev.ps1`); the Mac can't produce the MSI. Tauri's CLI is a per-project npm dev dependency, added in 1B.2; WiX v3 is fetched by `tauri build` itself.
- **§13.5 training-update flow** (`seed_rules_pack.json`, Verification step 14) is unbuilt. It's part of 1B, but whether v1 needs it is still open.
- **MSI signing** (architecture §14 #9): recommend click-through for 1B; resolve at 1B.2.
- **Lint:** `ruff` reports ~470 findings, nearly all style (`Optional[X]` → `X | None`, FastAPI `Depends` defaults). Non-blocking; a cleanup is in the backlog.
- **The repo lives on the iCloud-synced Desktop.** macOS has offloaded ("dataless") files inside `frontend/node_modules`, so builds and searches stall while files re-download; a first `tsc` took ~10 minutes on 2026-10-05. iCloud syncing `.git` and `node_modules` also risks repo corruption. **Recommend moving the project out of Desktop/Documents** (e.g. `~/code/`) or turning off "Optimize Mac Storage". This is the trainer's call; nothing in the app depends on the path.
- **Imports made before 2026-10-06** have no stored file, so "Fix mapping" can't reach them; delete + re-import each once (in a regular browser).
- **`best_effort_merchant`** returns the whole primary description column for single-column statements (the location parser works around it; decision 2026-07-21). Left as is because it feeds learned-map keys.

## Notes for next session

- Run `make test` (pytest), `make typecheck`, `cd frontend && npx vite build`, and `make e2e` before calling a change done.
- Migrations run to **`0019`**. A new migration must also be mirrored on the models (the test schema is built from them).
- **One DB session at a time** (decision 2026-10-07): never open a second session inside a request; non-session engine use goes in `db_state.exclusive()`.
- **One edit path:** every transaction edit goes through the manual-override endpoints (`PATCH /api/transactions/{id}`, `/bulk`, `/confirm`); they stamp green, write audit events, and teach the learned map.
- `make dev` uses `--reload`; editing backend files locks the DB, and the UI re-prompts for the passphrase (expected).
- Durable technical notes (cascade order, dedupe salting, seed export, etc.) now live at the bottom of `docs/changelog.md`.
