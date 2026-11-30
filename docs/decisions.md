# Decision Log

Running log of meaningful decisions and their reasoning. Newest entries at the top. Superseded decisions are kept (not deleted) and clearly marked. Consult this log before re-opening settled questions.

## Index — decisions in force (read this first)

A one-screen summary of what currently holds; each line names the entry with the full reasoning. Update this index whenever an entry adds, changes, or supersedes one of these.

- **Scope & phasing:** local-first, single machine (2026-05) · Phase 1A Mac app → Phase 2 reconciliation (pulled ahead, 2026-06-21) → Phase 1B Windows packaging/handoff → Phase 3 bank feeds after handoff (2026-10-05 Phase 3 audit) · phase gates are recorded in `current-status.md` (2026-10-05 project management).
- **Data model:** three-axis tagging, never untagged (2026-06-02) · cost centers are tags, not actors (2026-06-02) · sentinels are real values (2026-06-04) · two sub-flags, category + entity (2026-06-04) · sign convention money-out negative (2026-06-02), applied per saved mapping's **amount style** (2026-10-05).
- **Ingestion:** stdlib csv + JSON upload (2026-06-05) · dedupe key with reference/occurrence discriminator (2026-06-05) · live preview + notes column (2026-07-13) · `.xlsx` accepted, robust parsing (2026-07-13) · amount styles + reversed-sign warning (2026-10-05) · imports keep their file; an account's mapping can be fixed after import, in place (2026-10-06) · issuer templates recognised from the file's headers + "looks mapped wrong" warnings (2026-11-18).
- **Categorization:** category cascade before entity cascade; geography is a rule kind (2026-06-04) · rules may set one axis (2026-06-09) · learned map is category-only, global, confidence by repetition (2026-06-09) · card default is a soft prior (2026-06-04) · Claude API last, scrubbed payload, opt-in at ingest (2026-06-13) · sentinel colours by kind (2026-06-08) · stale-categorization queue dropped (2026-06-14).
- **Workspace & UI:** AG Grid is the daily workspace (2026-06-04) · one manual-override backend path (2026-06-08) · shared list primitives (2026-06-05) · rule reorder is display-only (2026-06-21) · balances shown in words, all uploads on the Import tab, in-app dialogs instead of browser popups (2026-10-08).
- **Reconciliation:** period-based per entity (2026-06-02) · one central account (2026-06-02) · idempotent runs + coverage gating (2026-07-13) · learnable deposit→building map (2026-07-14) · per-building threshold (2026-07-15) · carry-forward + write-offs (2026-07-18) · lump-sum split as child rows (2026-07-23) · editable reconciliation start date (2026-07-23) · central account's non-reimbursement activity: "left out of totals" categories, account-scoped rules first, money-out queue (2026-10-07).
- **Distribution:** Tauri + Python sidecar + Windows MSI, first-launch rekey (2026-06-04) · two-track build with `build/seed.db` (2026-06-04) · trainer (Mac) vs operator (Windows) (2026-06-04).
- **Bank feeds (Phase 3, not started):** Teller primary, SimpleFIN fallback, Plaid rejected; cutover date per account; posted-only; provider category deferred (2026-10-05 Phase 3 audit) · never browser automation (2026-05).
- **Database:** one shared SQLCipher connection; real transactions (explicit BEGIN) so a failed request leaves no partial writes, and sessions take turns on the connection (2026-10-07).
- **Ways of working:** short `current-status.md` + `changelog.md` + verification ledger + backlog; browser end-to-end tests are the UI's safety net (2026-10-05 project management).

---

## 2026-11-18 — Issuer templates + "does this download look mapped wrong?" warnings

**Context:** The trainer asked for a template per major card issuer (Citi, Chase, Amex, Discover and the rest) so import mappings are consistent, and for warnings when a download looks mapped incorrectly. Until now only Bank of America had an adapter; every other card was "Generic", and the only safety net was the reversed-sign warning (most rows money in).

**Decisions:**
- **One template per issuer** (`app/ingest/templates.py`): Chase, Citi, American Express, Discover, Capital One, Bank of America, U.S. Bank, Apple Card, Barclays, Wells Fargo. Each records the issuer's columns and how it signs amounts: Chase / BofA / U.S. Bank / Wells Fargo / Barclays write purchases negative ("signed"); Amex / Discover / Apple Card write them positive ("positive_out"); Citi / Capital One use Debit + Credit columns. Each becomes a choice in the card's Bank dropdown (`adapters/issuers.py`; BofA keeps its own adapter).
- **Recognised from the file's own header row**, not the card's bank setting, so a Chase export gets Chase's mapping even on a "Generic" card. Barclays' columns are too generic to call on their own, so its layout is only assumed for a card set to Barclays. The mapping is still the operator's to confirm and is saved per card + layout as before; templates only make the first suggestion right.
- **Two parsing gaps closed** (`service._split_header`): downloads with banner lines before the header (Barclays; raw BofA checking) — the header is the first row naming a date column that holds no date; and header-less downloads (Wells Fargo) — columns named after the matching template, else "Column 1…N". Files that imported before are read exactly as before.
- **Warnings, never blocks** (`app/ingest/checks.py`), in the live preview, on the import result (where a remembered layout imports without the form) and in Fix mapping: the mapping differs from the recognised issuer layout (with a one-click **"Use the <issuer> layout"**); the card is set to another issuer; none of the file's card numbers match the card's last 4; payments come out as money out; the amount column is blank on some rows (likely Debit/Credit); the description barely varies or is numbers; dates in the future or posted-before-transaction on most rows.
- **Layouts are best-known, not guaranteed:** banks change exports. An unrecognised file falls back to the guesser and the operator's mapping; the warnings and live preview are the safety net. Each issuer has a sign-convention test on a sample file (architecture §2.3); real anonymized files should replace the samples as they're obtained.

**Found on the way:** the live-preview endpoint rejected `amount: null`, which the form sends for a Debit/Credit layout, so **Debit/Credit statements never showed a live preview** (Capital One, Citi; also in Fix mapping). Fixed.

**Reasoning:** consistent mappings across people and months, and the most damaging mistakes (reversed signs, wrong card, a Debit/Credit file read as one column) caught before they reach the numbers. Verified: 271 pytest (24 new in `test_issuer_templates.py`), 9/9 Playwright (new: a Citi download recognised, mis-mapped, fixed with one click, imported).

---

## 2026-10-08 — UI overhaul: balances in words, one Import tab, in-app dialogs

**Context:** The trainer asked for a UI overhaul (Dashboards side by side, the bank import moved to the Import tab, scrollable/searchable review queues, a better reconciliation-runs screen) and a survey for more. A review on a throwaway demo DB plus a code survey found, among others: the Dashboards layout bug, a 5,000px-tall Reconcile tab (≈20,000px on real data), opposite sign conventions for building balances on two screens, and 14 browser `confirm`/`prompt` popups. The trainer approved three batches: their four requests, app-wide streamlining, and balances in words; Reconcile sub-tabs were declined.

**Decisions:**
- **Building balances are shown in words, never by sign:** "Owed to family $X" / "Overpaid $X" / "Settled", colour-coded (amber / blue / green), via one helper (`common/Balance.tsx`). Dashboards' tally (negative = owed) and runs' balance (positive = owed) keep their stored signs; only the display changes. The house-rules sign convention is untouched.
- **All statement uploads live on the Import tab**, with a switch between credit-card statements and the reimbursement bank statement (different processing, so different colour and wording). Reconcile links to it.
- **In-app dialogs replace browser popups** (`common/Dialog.tsx`). They work inside embedded browsers (the preview pane auto-cancels `confirm`, and the Windows app shell may too), match the theme, and can hold a form (the write-off now takes an amount and reason). Part 1 uses them in reconciliation runs; part 2 replaces the remaining popups app-wide.
- **Reconciliation runs are master–detail** with month presets ("Next unreconciled month" = the month after the latest run), summary tiles, and a side panel for a building's transactions.

**Reasoning:** less scrolling and fewer ways to misread a number; the same word means the same thing everywhere. Verified on the demo DB and by the browser tests (8/8, incl. a new write-off → undo check).

---

## 2026-10-07 — The reimbursement account's other activity: transfers, card payments, interest

**Context:** During V6 the trainer pointed out that the reimbursement account's statement is the account's **full raw activity**, not just reimbursements. On their real data (769 rows): about 380 deposits attributed to buildings; **124 deposits** stuck in "Deposits to attribute", mostly not reimbursements (transfers from checking 45, mobile deposits 29, Schwab 13, interest 11, trust transfers 5); and **all 250 outgoing rows** red on Needs-Review, almost all **credit-card payments** (Citi, Amex, Chase, BofA, Alliant) or transfers. The app offered no way to say "not a reimbursement", rules didn't apply to this account at all, and the house rules require every row to carry all three tags. A card payment must never count as spending: the charges it pays are already imported from the card statements.

**Decisions (trainer chose each recommended option):**
- **A category can be "left out of totals"** (`categories.exclude_from_totals`, migration 0019; a checkbox "In totals" in Settings → Categories). Starter categories **Transfer** and **Interest** have it on (added once; an existing category with that name is left as is). Rows in such a category keep all three tags (e.g. Transfer + Joint), so the three-axis rule holds as written, but count in **no** total: person spend, building tally, reconciliation runs and their drill-downs. They still show in the dashboards' recent list. Chosen over a "not tracked" cost center, which would have broken the house rule that a cost center is always a person, Joint or a building.
- **Rules run first on the central account, but only rules scoped to it.** A rule whose account list includes the central account tags rows before the deposit → building matching (and before the sentinel fallback for money out). Unscoped rules never apply there, because a card rule like "CHASE → Travel" would otherwise turn "CHASE CREDIT CRD AUTOPAY" into spending. Only the rule layer runs (no learned map, geography or card default on this account). **"Re-run rules" now re-runs central rows through the central classifier** (it used to skip them entirely), skipping split portions and hand-set axes, so a new rule reaches rows already imported.
- **On the Reconcile tab:** the deposits queue gains **Not a reimbursement…**, and a new **Money out to review** queue lists the account's untagged outgoing rows. Both open an editor under the row (category + who it belongs to, people or buildings) with an optional **Make a rule** (pattern suggested from the description, e.g. "CITI AUTOPAY", with a live count across the whole account and a warning if it would also catch deposits already matched to a building). Tagging goes through the normal manual override (one edit path); the rule is a one-off rule scoped to the central account, then rules re-run.
- A real expense paid from this account can be tagged to a person (counts as their spending) or to a building (counts as a charge it owes); only "left out of totals" categories are skipped.

**Reasoning:** keeps the house rules' three-axis model intact, prevents double-counting card payments, and turns ~370 manual decisions into a handful of rules that also cover future statements. Verified: 239 pytest (5 new in `test_central_other_activity.py`), `tsc` + `vite build` clean, 8/8 Playwright (new: card payments tagged Transfer via a rule from the queue, interest marked "not a reimbursement", every total unchanged).

---

## 2026-10-07 — Database transactions: send BEGIN ourselves; sessions take turns on the one connection

**Context:** Found 2026-10-06 while building the import re-map "Review changes" dry run, which wrote rows and then called `rollback()` — and in the browser e2e run the changes stayed. Cause: `app/db.py` opens SQLCipher with `isolation_level=None`, which puts the driver in **autocommit** mode. No `BEGIN` was ever sent, so every write was saved the instant it was flushed, and `get_session()`'s "commit on success, roll back on error" could not undo anything. Any endpoint that flushes and then fails (validation after a flush, a multi-row loop that errors midway) left partial writes behind. A test reproduced it on a real encrypted DB: a 5-row loop failing at row 3 left 3 rows behind. The re-map dry run was rewritten to compute without writing, but the general problem remained.

**Decisions:**
- **Send BEGIN ourselves**, SQLAlchemy's documented recipe for pysqlite-style drivers: an `engine` `"begin"` event runs `BEGIN`; the driver's `commit()`/`rollback()` then really end the transaction. A request's writes are now all-or-nothing.
- **Sessions take turns.** Every session shares one connection (StaticPool), and FastAPI runs requests on a thread pool. With real transactions, two sessions open at once would collide ("cannot start a transaction within a transaction", or one request's rollback undoing another's writes); a test without the turn-taking hit 7 errors across 6 threads. So `_DBState` holds a lock for the whole life of a session (`db_state.exclusive()`). Migrations and the seed.db export take a turn too, and `lock()` waits for an in-flight session before closing the connection. A plain `Lock`, not an `RLock`, because FastAPI may open a request's session on one worker thread and close it on another.
- **Waiting is bounded:** a request waits up to `session_wait_seconds` (120 s) for the previous one, then gets a **503 "database is busy"** (`DatabaseBusy`) instead of hanging. This also guards against the thread pool filling with waiters.
- **Pragmas move into the connection creator**, before any transaction: inside a transaction SQLite ignores `foreign_keys` and refuses to change `journal_mode`. WAL and `busy_timeout = 5000` are unchanged. (The old `"connect"` listener never fired, because StaticPool's one connection already existed when it was registered.)

**Alternatives considered:** a real connection pool (one connection per thread, with WAL letting readers run alongside a writer) would allow true concurrency. Rejected for now: it changes the one-connection design (architecture §12), needs `BEGIN IMMEDIATE` or retry handling for write conflicts, and a single-user local app gains little from it. Revisit only if the UI feels slow during long operations.

**Consequences:** requests no longer overlap. A long request (a big import, a bulk "Ask AI", which already runs its API calls in parallel inside one request) makes other requests wait until it finishes; the UI may show a spinner meanwhile. Future migrations run inside a transaction, so a failing migration rolls back cleanly instead of leaving a half-changed schema. **Never open a second session while holding one**: it would wait on itself until the 120 s limit. Tests: `backend/tests/test_db_transactions.py` (8, on a real SQLCipher file).

---

## 2026-10-06 — Fix an account's column mapping after import ("Fix mapping")

**Context:** The trainer asked to be able to fix a mapping after import, "in case I do something wrong", and suggested it should work **by account, not by import**. Until now the only fix was "Undo & re-map" on the import result screen: right after an import, it deletes the rows and re-imports. After leaving that screen, the only path was to delete the import (losing manual edits) and find the original file again, because the app didn't keep it.

**Decisions:**
- **Every import keeps its file** (as CSV text; an `.xlsx` after conversion) **and the mapping it was read with**, on `source_files` (migration **0018**). The DB is SQLCipher-encrypted, and the `seed.db` export already strips `source_files`, so stored statements never ship.
- **"Fix mapping" lives on the Accounts tab, per account** (cards and the reimbursement account). The mapping is already saved per account + header layout, so the fix applies to every stored statement of that layout, and future imports use it too.
- **Rows are updated in place, not deleted and re-imported.** Each transaction is matched to its file line by rebuilding the old mapping's dedupe keys (force-imported duplicates carry the line in their salted key). Dates, amount, description, merchant and location are rewritten. **Hand-set category/cost-center tags are kept** (same per-axis rule as "Re-run rules"), and notes are replaced only if the operator hasn't edited them. Rows are re-tagged **only when what tagging looks at changed** (merchant, description, location, amount magnitude; the sign too on the central account), so a sign-only fix keeps every tag, AI ones included. Each changed row gets a `remapped` audit event (visible in the Why panel's history).
- **Lines the old mapping couldn't read are imported** if the new mapping can read them (and they don't duplicate an existing row).
- **All-or-nothing:** if any existing row can't be read under the new mapping, or would duplicate another transaction, nothing changes and the problems are listed. Split deposits are left as they are.
- **Review before apply:** "Review changes" shows counts (rows changing, sign flips, re-tags, kept manual tags, new rows) and before/after samples. It is a **compute-only dry run** of the same code path, not write-then-rollback, because the app's SQLCipher connection runs in autocommit mode and a rollback would not undo flushed writes (found by the browser test; a separate task was raised to fix rollback app-wide). No `window.confirm()` popups: the review screen is the confirmation (the in-app preview pane auto-cancels popups).
- **Older imports** (made before 0018) have no stored file. They're listed in the panel with a note to delete and re-import each once.

**Reasoning:** in place keeps the operator's work (tags, notes, row identity in the audit history) when a mapping mistake is found late, which a delete + re-import would lose. Keeping the file is what makes "later" possible at all. Verified: 233 pytest (9 new in `test_remap.py`), `tsc` + `vite build` clean, 7/7 Playwright e2e (new: wrong signs fixed in place with a hand-set tag kept).

---

## 2026-10-05 — Project management: one-page status, changelog, verification ledger, gates, backlog, browser tests

**Context:** A review of how the project is run (asked by the trainer before considering a "let Claude loose" loop) found: `current-status.md` had grown to ~300 lines of slice history — too long to read in one pass at the start of every session, and partly stale (e.g. "migrations run to 0009"; the README still said "slice 1A.1"); about a dozen slices carried a scattered "not yet clicked through in a browser" note with no single list; phase gates were implied, not recorded (Phase 2 began before the 1A live-in gate was formally closed); small UX requests were interleaved with phase work; and the 860-line decision log had no summary.

**Decisions:**
- **`docs/current-status.md` is one page:** phase + gates, in progress, next steps, verification owed, known issues, notes for next session. The per-slice history moved verbatim to **`docs/changelog.md`** (newest first), which sessions consult only when needed.
- **Verification ledger:** the "Verification owed" checklist in `current-status.md` is the single list of click-throughs the trainer still owes. **Rule:** no new feature slice starts while more than 5 items are open (bug fixes and the tests that close items are exempt).
- **Phase gates are recorded** in a small table (gate, status, date approved). Nothing is marked approved without the trainer saying so.
- **`docs/backlog.md`** collects small UX requests; they're done in occasional polish batches, so phase work doesn't drift.
- **Browser end-to-end tests (Playwright)** cover the daily loop against a throwaway encrypted DB (`make e2e`; 6 tests: first launch + setup wizard, card import with the reversed-sign warning, grid, building tally, central import → reconciliation run, undo & re-map). The backend runs on port 8765 and Vite on 5174 (via a `RECON_API_URL` proxy override), so a running `make dev` is unaffected. They are what makes the UI checkable without a human, and the precondition for any unattended "gauntlet" loop.
- **Spike before planning:** risky technology (PyInstaller + SQLCipher on Windows, Tauri, a bank-feed widget inside the Tauri webview) gets a throwaway proof first, before slices are planned around it.
- **An index of decisions in force** sits at the top of this log.

**Reasoning:** keep each session's required reading small and current; make "what's owed" and "what's approved" explicit; give the UI an automated check. No change to the house rules' substance; CLAUDE.md's reading list gains the backlog and changelog pointers.

---

## 2026-10-05 — Bank statement styles: sign convention per saved mapping ("amount style")

**Context:** Only two ingestion adapters exist (Bank of America and Generic), and both take the file's signs as written. Many card issuers export charges as **positive** numbers, and some banks use **separate Debit / Credit columns**. A positive-charge card set up as "Generic" would have stored every charge as money *in*, silently making building tallies look overpaid; the CSV import had no control to fix it (only the Historical import had a per-sheet flip-sign toggle). `CR`/`DR` suffixes and trailing minus signs (`82.34-`) were also unreadable.

**Decisions:**
- **The column mapping gains an `amount_style`:** `signed` (one column, money out negative), `positive_out` (one column, money out positive), or `debit_credit` (two columns; magnitudes are used, so a bank that writes debits as negative still works). Chosen in the import form and **saved with that card's mapping**, so it's a per-card setting, not code (house rule: nothing bank-specific hardcoded in the categorizer; adapters stay for *suggestions*).
- **The adapter supplies only the default** (`flip_sign` → suggested style). Mappings saved before this change have no style → the adapter default → identical behaviour. No migration (mappings are stored as JSON).
- **`CR`/`DR` suffixes are authoritative** (DR = money out, CR = money in, whatever the file's style); a trailing minus is negative.
- **Reversed-sign warning:** for **credit-card** accounts, if more than half of a file's rows (min. 4) come out as money in, the live preview and the import result say so in plain language, and the result offers **"Undo & fix the mapping"**, which removes the just-imported rows and reopens the form pre-filled (saving overwrites the remembered mapping). An **"Undo & re-map"** button is also available on every import result, for a remembered layout that turns out wrong. The central account is exempt (deposits legitimately dominate).
- **Refines architecture §2.3:** the sign-convention test is per **amount style** (plus BofA's adapter test); a recorded sample file per real bank the family uses should be added to `backend/tests/` as one is obtained (anonymized).
- **Not changed:** the Historical import keeps its per-sheet flip-sign toggle (dev/training tool).

**Reasoning:** sign errors are the most damaging silent failure in this app (they invert every tally). Making the convention an explicit, visible, saved choice, plus a check that catches the common mistake, covers any bank without a new adapter per bank. Verified: 224 pytest (14 new in `test_amount_styles.py`), `tsc` + `vite build` clean, and the browser tests exercise the warning → fix → import path and the re-map path.

---

## 2026-10-05 — Phase 3 (bank feeds) plan audit: 13 decisions

**Context:** The trainer asked what's needed to auto-download bank data (Plaid or similar). The Phase 3 plan was a sketch (2026-05 entry + architecture §11/§11.1). Checking it against the code found real problems: §11 claimed a feed row would "dedupe cleanly" against an earlier CSV import — false (the key hashes the description and the bank's reference number, which differ between a CSV and a feed); the `TransactionSource` interface it describes doesn't exist; five call sites decide "is this a central-account row?" by `source == 'csv_central'`, so feed rows on the central account would silently lose central protection; §12 still described a separate `secrets.enc` file (secrets moved into the DB in 1A.9); and pending transactions, coverage gating, sync triggers, reconnects, signs, and seed handoff weren't covered.

**Decisions:**
- **D1 — When:** Phase 3 stays **after** the 1B handoff. Start gate: the operator has run v1 (CSV-only) through at least one full monthly reconciliation on real data.
- **D2 — Provider:** **Teller stays primary**; **SimpleFIN Bridge** is the documented fallback (~$15/yr, up to 25 institutions, about once-a-day refresh, ≤24 requests/day); **Plaid is rejected** (production access is aimed at companies with per-connection pricing — heavy for a local family app). New schema/code uses provider-neutral `feed_*` names. Pricing and coverage of the family's actual banks are **re-verified at kickoff** — the 2026-05 "free tier (100 connections)" claim could not be confirmed on 2026-10-05.
- **D3 — New outside party:** a bank-data provider is allowed as an **inbound-only** source. The app sends it only its own credentials (app certificate/key, per-connection access tokens) and provider account ids — never transaction data, names, tags, or Claude output. Bank logins happen inside the provider's widget; the app never sees or stores bank passwords. Accepted trade-off: the provider has read access to linked accounts. Written into the house rules' Security section.
- **D4 — CSV↔feed duplicates:** a **cutover date per account** (`accounts.feed_start_date`; suggested = the day after the account's last CSV `coverage_end`, operator confirms). Feed rows before it are dropped. Feed rows dedupe on `sha1("feed", account_id, provider, provider_txn_id)`. A CSV row on/after the cutover gets a **probable-duplicate** check (same account, same amount, date within ±3 days of an unmatched feed row) → shown in the existing *View skipped → Force-import* panel.
- **D5 — Pending:** import **posted transactions only**; each sync re-fetches an overlap (last `coverage_end` − 10 days) to catch late posts — provider-id dedupe makes the overlap safe.
- **D6 — Signs:** one adapter per provider with a sign-convention test from a **recorded real response**, per account type (card and depository). Nothing assumed from docs.
- **D7 — Coverage:** each successful sync writes a `source_files` row (`"<Provider> sync <date>"`, payload sha256, `coverage_start` ≥ cutover, `coverage_end` = sync date − a **settle margin**, default 3 days, editable in Settings). An empty successful sync still records coverage; a failed sync records nothing. `reconcile.coverage_gaps()` and the coverage timeline work unchanged.
- **D8 — Ingest seam:** drop §11's `TransactionSource` class hierarchy; instead extract `run_ingest`'s post-parse half into one shared `ingest_normalized_rows(...)` used by both the CSV path and the feed path.
- **D9 — Central rows:** `transactions.source` means **provenance only**; central-account behaviour (deposit-split eligibility, "Re-run rules" protection, the unmatched-deposit queue, deposit-map teaching) keys on **`account.kind == 'central'`**. Switched in the same slice as D8.
- **D10 — Sync + reconnect:** **"Sync now"** plus **auto-sync on unlock** if the last sync is older than 24h (setting); no background scheduler, no webhooks (local-first: no public endpoint). A connection needing re-login → `needs_reauth` → a **red** flag-dock entry; a linked account whose last good sync is older than N days (default 7) → red dock entry.
- **D11 — Screens:** Settings → *Bank connections* (provider credentials write-only; Connect / Reconnect / Disconnect; status + last synced); each provider account is **linked explicitly** (suggested by last4, never auto-linked; one-to-one) and the cutover is set there; Accounts tab shows a 🔗 badge. **Kickoff spike:** confirm the provider's connect widget runs inside the Tauri webview; fallback is the system browser + localhost callback.
- **D12 — Provider category layer: deferred.** Store the raw category from day one (rename the always-NULL `teller_category_raw` → `feed_category_raw`), but no cascade layer in the first cut; after a month of data, measure how often it agrees with what the operator confirmed, then decide.
- **D13 — Seed / disconnect:** `seed_export` strips feed connections + access tokens (they belong to whoever logged in); the provider *app* credentials may be pre-populated like the Anthropic key; disconnect revokes the token and **keeps** imported rows, and the account falls back to CSV (the cutover + D4 check still protect it).

**Phase 3 slices:** 3.0 kickoff spike (re-verify provider + coverage, capture fixtures, widget-in-Tauri check) → 3.1 ingest seam + central-by-account-kind refactor (no behaviour change) → 3.2 provider adapter + sign tests + migration (`feed_connections`; `accounts.feed_provider` / `feed_account_id` / `feed_start_date`; `feed_category_raw` rename) → 3.3 sync engine (posted-only, overlap, provider-id dedupe, cutover, coverage, probable-duplicate check) → 3.4 UI + dock + seed-export strip → 3.5 category-layer review.

**Supersedes:** architecture §11's `TransactionSource` hierarchy and its "dedupes cleanly" claim; §11.1's "Teller becomes cascade layer 4" (now a deferred candidate); and the 2026-05 entry's "free tier (100 connections)" claim (to be re-verified). Architecture §2, §2.2, §3.1, §3.5, §11, §11.1, §12, §13.4 and the house rules were updated to match.

---

## 2026-07-28 — Workspace grid: drag-to-resize row height ("zoom")

**Context:** Trainer wanted to "zoom" the Workspace rows to fit more on screen / scroll faster, without the browser's global zoom blowing up the whole app.

**Decision:** Added a **↕ Rows** handle in the grid toolbar — press and drag up/down to set the grid's uniform row height live (drag down = taller), double-click to reset, clamped 28–80px (default 42). The chosen height is persisted in `localStorage` (`workspace.rowHeight`) per the trainer's request. Implemented via AG Grid's `rowHeight` prop + `api.resetRowHeights()` (throttled to one `requestAnimationFrame` during drag). Text stays 13px — this is a density control, not a font zoom. **Columns were already drag-resizable** (`defaultColDef.resizable`), so this completes the Excel-style "resize cells" pair. Rows share one height in a data grid, so per-row drag (true Excel) isn't possible — a uniform row-height control is the practical equivalent (confirmed with the trainer before building).

**Reasoning:** delivers the "fit more rows, move up/down quickly" outcome with a discoverable handle; scoped to the grid, not global zoom. `tsc` + `vite build` clean.

---

## 2026-07-28 — Categories tab: internal scroll + sortable columns

**Context:** With many categories the tab became one long page scroll, and there was no way to reorder the *view* (only the saved manual drag order).

**Decision:** Wrapped the list in an internal scroll (`max-height` + `overflow-y`, sticky header) so the page doesn't grow unbounded. Made the column headers clickable to sort — **Name** (A→Z / Z→A), a new **Tagged** column (most / least tagged), **Status** (active / inactive first); a third click on a column returns to manual order. Added a **name search** box that filters the list. Both a column sort **and** an active search **pause drag** (mirrors the Rules tab's search-pauses-drag rule, since a filtered/sorted view can't be manually reordered coherently); a **"Manual order"** button clears both to re-enable dragging. Frontend-only — all the data (name/count/active) was already loaded.

**Reasoning:** ergonomics for a growing category list without disturbing the manual `sort_order` (still the pickers' order). `tsc` + `vite build` clean.

**Follow-up (same day):** extracted the sort header + click-cycle helper into `components/common/TableSort.tsx` and generalized the scroll/search CSS to `.list-*` (from `.cat-*`), then applied the same treatment to the Reconcile tab's **Learned deposit attributions** panel — search (payer or building), sortable **Payer / Building / Matched** columns, and internal scroll. That panel has no manual drag order, so there's no drag/sort tension there; a **Clear** button resets sort + search.

---

## 2026-07-28 — Dashboards UX: window next to entity, custom date range, full-width

**Context:** Follow-up trainer feedback on the dashboards.

**Decisions:**
- **Window selector moved next to the entity name** (detail header), keeping the state **global** (in the panel) so it still carries across entities — the 2026-07-23 top-bar placement meant scrolling up to change it. (Supersedes that placement *for the window only*; the reconciliation-start-date control stays in the top bar.)
- **Custom date range** added alongside 30d/90d/1y/All: a "Custom" button reveals from/to date inputs and re-fetches the detail scoped to that range. `entity_detail` gained optional `range_start`/`range_end` (computed from the already-loaded transactions — no extra query): for a person it returns a `custom_window` (spend-by-category over the range), and for both kinds it scopes `recent` to the range (so ranges older than the top-200 all-time list are reachable). Presets stay client-side/instant (one fetch); only custom triggers a refetch.
- **Dashboards go full-width** (`.panel.dash-panel { max-width: none }`, overriding `.panel`'s 720px cap). Changed `.dash-tally-row` to cluster left (was `space-between`) so the tally + sparkline don't drift apart when wide.

**Reasoning:** ergonomics for the daily dashboard loop. Verified: **210 pytest** (3 new: custom-range scopes personal spend + recent, business scopes recent-not-tally, endpoint accepts range), `tsc` + `vite build` clean.

---

## 2026-07-23 — Reconciliation Chunk C4: lump-sum deposit split across buildings (2.6)

**Context:** One reimbursement deposit can cover multiple buildings (a management company's single check for several properties) and/or multiple months. Trainer confirmed **both happen**. C3 carry-forward already nets a single-building lump sum across months (the deposit reduces the running balance), so the remaining gap is the **multi-building split** — today a deposit attaches to one building only.

**Decisions:**
- **Split = replace one deposit with N per-building child reimbursements** (migration **0017**: a `deposit_splits` snapshot table + `transactions.deposit_split_id`). Each child is an ordinary building-tagged reimbursement (`source='csv_central'`, green, `entity_source='deposit_split'`), so reconciliation, dashboards, and carry-forward need **zero special-casing** — each building's portion nets that building's carry-forward running balance, which already spans months. This **composes C4 with C3** to cover "both."
- **Chose child rows over an allocation table** precisely for that minimal blast radius (no `deposit_allocations` table that every aggregation path would have to read).
- **Exact allocation:** the split must sum to the deposit amount (no reimbursement money created or lost), each portion targets a distinct active building; validated server-side (422 otherwise).
- **Undoable:** the original is snapshotted, so Undo deletes the children and restores the deposit to the attribution queue (Needs-Review). The first child keeps the original `dedupe_key` so a re-import still dedupes.
- **Oldest-first suggestion:** `suggest_allocation` covers the buildings the family is owed by, ordered by their oldest outstanding charge, until the deposit is exhausted — seeds the editor; any remainder beyond total owed is surfaced for the operator to place.
- **Central-protection holds:** children are `source='csv_central'`, so "Re-run rules" skips them (0016 guard) and they never re-enter the unmatched-deposits queue.
- **Migration note:** the `deposit_split_id` column is added **without** an inline FK (SQLite can't ALTER-ADD a constrained column without a full table rebuild, which would risk the STORED `flag_color_effective` generated column). SQLite doesn't enforce FKs by default; the model keeps the `ForeignKey` for the ORM.
- **UI:** a "Split…" action in the Reconcile tab's "Deposits to attribute" queue opens an editor (pre-filled oldest-first, add/remove buildings, live "remaining", apply only when fully allocated); a "Split deposits" list shows past splits with Undo.

**Reasoning:** delivers the one genuinely new capability (multi-building) while reusing C3 for the multi-period dimension. Endpoints: `GET …/deposits/{id}/split-suggestion`, `POST …/deposits/{id}/split`, `GET …/splits`, `DELETE …/splits/{id}`. Verified: **207 pytest** (9 new), migration chain applied to head **0017** on a scratch DB, `tsc` + `vite build` clean. **Chunk C (reconciliation) is now feature-complete — C1–C4.**

---

## 2026-07-23 — Dashboards: global window selector (was per-entity)

**Context:** The 30d/90d/1y/All window selector lived inside each entity's detail view, so it *looked* per-building even though the `windowDays` state was already lifted to the panel. The trainer had to re-set it while clicking through buildings.

**Decision:** Moved the selector out of `DashDetail` up to the Dashboards top bar (labeled "Window"), next to the reconciliation-start-date control — one global control that applies to whichever entity is open (drives recent-activity filtering for both kinds + spend-by-category for people). Kept it **per-session view state** (resets to 90d on reload) at the trainer's request — no persistence. Frontend-only; `tsc` + `vite build` clean.

---

## 2026-07-23 — Editable reconciliation start date (post-setup)

**Context:** The dashboard building tally is the signed sum of a building's charges **on/after `reconciliation_start_date`** (§8.2 invariant). That date was only settable in the setup wizard, which never reappears after setup completes — so a building whose charges predate it reads **$0** with no way to fix it. The trainer hit exactly this: Eagle Ridge and Grand Oaks showed $0 (their charges predated the start date) while a building with later charges showed a balance. This is distinct from the reconciliation *run window* (per-run) — the two date controls were being conflated.

**Decision:** Added a way to change the reconciliation start date after setup:
- **`PUT /api/setup/reconciliation-start-date`** — updates only that one Setting; it does **not** re-run the wizard, seed rules, touch cost centers, or flip the `setup_completed` flag. Reconciliation runs are unaffected (they use their own window).
- A shared **`ReconciliationStartDate`** editor, rendered in **both** places the trainer chose: the **Dashboards** panel (a full-width top bar, where the "$0" is seen — reloads the summaries on save) and **Set up → People & Buildings**.

**Reasoning:** The start date is a global tally anchor the operator legitimately needs to adjust as they backfill history; leaving it setup-only was a real gap. Keeping it a dedicated single-setting endpoint (vs. re-POSTing the whole setup payload) avoids side effects. Verified: 198 pytest (added: a building charge before the start date reads $0, then moving the date earlier via the endpoint pulls it into the tally; the update leaves `setup_completed` alone), `tsc` + `vite build` clean.

---

## 2026-07-21 — Fix: location parser dropped locations (geography rules never fired)

**Context:** Trainer's real card ("Rec Test 1 8852") had charges like `BAYOU ROOFING LLC Hobbs NM Hobbs NM` with correctly-configured City/State geography rules that never auto-tagged. Root-caused to two compounding bugs in `app/ingest/location.py`, both of which left `transactions.location_city/location_state` **NULL**, so the geography cascade layer had nothing to match.

**Bugs found:**
1. **The merchant-strip was destructive.** `parse_location(description_raw, merchant)` strips a leading merchant prefix so an all-caps merchant doesn't bleed into an all-caps city run. But `best_effort_merchant` (an un-refined slice-1A.3 helper) returns the **entire primary description column** verbatim, so for a single-column statement the "merchant" *was* the whole string — stripping it erased the location and returned `(None, None)`. This only worked for Bank of America because its Payee/Address live in separate columns, so the merchant really was a short prefix (which is why tests/DoD passed but a real single-column card failed).
2. **Mixed-case cities didn't parse.** The space-form regex only accepted an ALL-CAPS city (`[A-Z][A-Z.'\-]+`), so `Hobbs` / `Shreveport` (Title-case, as many exports emit) matched nothing.

**Fix (parser only — no schema/API/frontend change):**
- **Non-destructive merchant strip:** *prefer* the merchant-stripped parse, but only use it when it still yields a location; otherwise parse the full description. So a whole-string merchant guess no longer erases anything, while BofA's clean-prefix case still gets the precise city.
- **Title-case city support:** added a Title-case trailing-city form tried after the ALL-CAPS form. A Title-case word must contain a lowercase letter, so the city run **stops at the all-caps→Title-case boundary** — `BAYOU ROOFING LLC Hobbs NM` yields `Hobbs`, not the merchant. Preserves the "over-capture, never mis-attribute" philosophy (a spurious city just won't match a real rule).
- `best_effort_merchant` was deliberately **left unchanged** (it feeds the grid's merchant column and the learned-vendor-map keys — changing it is broad/risky); the parser fix neutralizes its over-return locally.

**Applying to existing data:** already-imported rows have NULL location, and `_recategorize_one` back-fills location when both fields are NULL — so **"Re-run rules"** re-parses them with the new parser and the geography rules then tag them (verified end-to-end). New imports tag at ingest.

**Verified:** 197 pytest (added 3 parser unit tests for Title-case + non-destructive strip, 1 geography ingest test for a single-column mixed-case row; all prior location/geography tests unchanged), plus an end-to-end sim of "Re-run rules" turning a NULL-location `BAYOU ROOFING LLC Hobbs NM` row into a `Hobbs → Bayou Building` geography tag.

---

## 2026-07-18 — Reconciliation Chunk C3: carry-forward of outstanding balances + write-offs (2.7)

**Context:** Runs were standalone snapshots — each window computed `outstanding = charges − reimbursements` in isolation. The trainer's real reimbursements lag across months, so an unpaid balance must roll forward into the next run rather than disappear, and a genuinely uncollectible balance must be dismissible. Architecture §10 slice 2.7: "outstanding balances roll forward to the next run unless explicitly written off."

**Decisions:**

- **Statement-ledger model per building/run** (migration **0016**): `reconciliation_entity_results` gains `opening_cents` (carried in), `writeoff_cents` (forgiven this run), and `closing_cents` = `opening + outstanding − writeoff`. `outstanding_cents` **keeps its old meaning** (period delta = charges − reimbursements) so every prior test/behaviour is unchanged; carry-forward layers on top. `closing_cents` is the running balance that rolls forward and now drives `status` (settled/outstanding/overpaid) and the report/runs-list headline.

- **Chain by window chronology, overlap-safe.** A run's predecessor is the run with the greatest `window_end` **strictly before** this run's `window_start`. Sequential (e.g. monthly) periods chain cleanly; overlapping windows (the default "last 90 days") get no predecessor, so a balance is never counted twice. No new "period" concept or non-overlap constraint was imposed — the operator keeps running arbitrary windows; only contiguous ones carry.

- **Store + cascade-recompute** (`reconcile.recompute_all`), not recompute-on-read. Opening/closing are persisted (auditable ledger), and any mutation — new run, idempotent re-run, add/undo write-off, delete run — recomputes **all** runs in window order via a left-fold. Runs and buildings are few, so this is cheap and guarantees no stale opening balances downstream. Rejected recompute-on-read because a reconciliation should be a saved artifact, not silently redefined by later edits.

- **Idle buildings with a carried balance now appear.** The old "skip idle building" rule would have silently dropped a forgotten balance; a building is now included if it has activity **or** a non-zero opening **or** a write-off.

- **Write-offs are their own table** (`reconciliation_writeoffs`: run, building, positive `amount_cents`, optional reason), not recomputed with the results — so an idempotent re-run of a window preserves the operator's decisions. Deleting a run cascades its write-offs. Endpoints: `POST /api/reconciliation/runs/{id}/writeoffs` (returns the updated report) and `DELETE /api/reconciliation/writeoffs/{id}` (undo → balance rolls forward again). The UI's one-click "Write off" forgives the full current balance (settles to 0) with an optional reason; partial amounts are allowed by the API.

**Reasoning:** This is the standard accounts-receivable statement model (opening → activity → write-off → closing), which matches how a family office actually tracks what each building still owes. Backward-compatible by construction (kept `outstanding_cents` semantics). Verified: **193 pytest** (10 new: carry-forward, idle-with-balance, cascade-on-edit, full/partial write-off, undo, delete-reopens-downstream, overlap-no-double-carry, write-off validation, endpoint round-trip), migration chain applied to head **0016** on a scratch DB (new columns + table present), `tsc` + `vite build` clean.

---

## 2026-07-18 — Reconcile tab's import history scoped to that tab's uploads

**Context:** `ImportHistory` listed *every* upload in both the Import tab and the Reconcile tab, so credit-card statements bled into the reimbursement-account view.

**Decision:** `ImportHistory` gained an optional `accountId`; when set it filters to that account's uploads and drops the redundant "Account" column. `ImportPanel` passes `pinned?.id`, so the Reconcile tab (pinned to the central account) shows only statements uploaded there, while the unpinned Import tab is unchanged (shows all). Pure client-side filter on the existing `account_id` each row already carries — no backend change.

**Reasoning:** "Files uploaded in the Reconcile tab" ≡ "files on the central account," because that uploader can only ever write to the central account. Verified: `tsc` + `vite build` clean.

---

## 2026-07-15 — Protect central account from "Re-run rules"; surface delete for statement uploads

**Context:** Two central-account gaps found while explaining how the bank statement gets categorized: (1) "Re-run rules" would wipe auto-attributed central deposits back to sentinels, and (2) there was no UI to delete a bank-statement upload.

**Decisions:**

- **The central account is now skipped by the standard cascade re-run.** `_recategorize_one` early-returns for any row with `source == 'csv_central'`, so **"Re-run rules"** and learning-propagation never touch central-account rows — the central account has its own deposit → building attribution (`ingest/central.py`) that the standard cascade doesn't understand, and re-running it clobbered the Reimbursement/building tags. One guard covers all cascade re-run paths (`recategorize`, `_propagate_learning`, `recategorize_account`). Manual edits on central rows are still respected (they took the override path). Depositing this in `_recategorize_one` (not just the endpoint) keeps it robust regardless of caller.

- **`ImportHistory` gained a per-row Delete**, reusing the existing `DELETE /api/imports/{id}` (which already cascade-deletes the file's transactions + events + the `source_files` row and frees the dedupe slots). It was never surfaced in the import-history log; now it is, so a bank-statement upload — or any card upload — can be removed from the **Import** tab *and* the **Reconcile** tab (which reuses `ImportPanel`). Deleting a central upload fires `onImported` (renamed intent: "something changed") so the Reconcile tab's "Deposits to attribute" queue + rules refresh.

**Reasoning:** the protection is a correctness fix (a deliberate "Re-run rules" shouldn't silently break reconciliation); the delete is exposing capability that already existed backend-side. Verified: 183 pytest (added: re-run-rules leaves a central deposit's attribution intact), `tsc` + `vite build` clean.

---

## 2026-07-15 — Post-setup "People & Buildings" management panel

**Context:** Cost centers (people + buildings) could only be created during the one-time setup wizard — the backend has full CRUD (`POST/PATCH /api/cost-centers`) and `api.createCostCenter` existed, but nothing in the running app called it. The trainer needed to add people/buildings after setup.

**Decisions:**

- **New "People & Buildings" panel** (`CostCentersPanel.tsx`) in the **Set up** nav row (first, before Accounts/Categories/Rules — entities are foundational). Frontend-only; reuses the existing cost-center endpoints. Add a person/building, click-to-rename, and **activate/deactivate**.
- **Soft-delete only** (no hard delete), matching the backend (there's no DELETE on cost centers) and the architecture's archive-not-delete stance: deactivating keeps past transactions tagged to the entity and just drops it from the pickers. Sentinels are excluded from the panel (they're never listed/editable).

**Reasoning:** The capability already existed end-to-end except for the UI surface; this closes that gap with a small management panel consistent with the Categories panel. Verified: `tsc` + `vite build` clean (no backend change).

---

## 2026-07-15 — Reconciliation Chunk C2: per-building red-flag threshold (2.9)

**Decisions:**

- **Threshold lives on the cost center** (`cost_centers.tally_threshold_cents`, migration **0015**; magnitude in cents, **NULL = off**). Monitoring is **opt-in per building** — no threshold set means the building is never auto-flagged. Only business cost centers use it. Edited from the entity dashboard (per §5.4) via the existing cost-center PATCH (present-in-payload check so it can be *cleared*, not just changed).
- **Flag rule** (one shared helper `dashboards.tally_flagged`): a threshold is set AND the building is owed more than it (`tally < -threshold`) **or** is overpaid (`tally > 0`). Reused by both the dashboard and the flag dock so they can never disagree.
- **Two surfaces** (§5.4 + §7.1): the entity dashboard shows a red banner + a red dot in the buildings list + an inline threshold editor; the **flag dock** gains a "Building balances out of range" section (`GET /api/dock` → `tally_alerts`), each clickable to filter the grid to that building. The dock's Details toggle shows "⚠️ N over range" when there are alerts and no overdue bills.
- **No new run/compute** — reuses the dashboard running tally (signed sum since reconciliation start), so C2 is purely a threshold + surfacing layer.

**Reasoning:** the smallest, self-contained Chunk C slice; opt-in keeps it noise-free until the operator sets a threshold, and the single shared rule keeps the dashboard and dock consistent. Verified: 182 pytest (flag rule incl. overpaid + no-threshold; summary/detail fields; dock alerts; patch set/clear/omit), migration 0015 applies on a real SQLCipher DB, `tsc` + `vite build` clean. Next: **C3** carry-forward (2.7).

---

## 2026-07-15 — Architecture audit: course confirmed (full Chunk C + commit to Windows packaging)

**Context:** After a run of validation-driven fixes (CSV/xlsx robustness, central-account visibility) and inserted features (deposit-map, attribution UX), stepped back to audit the plan vs. the end goal (a Windows MSI handed to a non-technical operator). Findings: the side-tracks were *mostly* legitimate — real bugs surfaced by the live-in validation, which is what that period is for — but two real drifts: (1) we're deepening Phase 2 while **1B.2/1B.3 packaging** (the only thing that makes this shippable) sits blocked/untouched; (2) Chunk C's **C3/C4** risked being speculative complexity if the trainer's reimbursements don't actually lag across periods.

**Decisions (trainer's calls):**

- **Commit to the Windows packaging path.** The trainer will stand up a Windows environment (VM on the Mac, or a Windows box) with the Rust/Tauri CLI + Python/PyInstaller + Wix toolchain, so **1B.2** (Tauri shell + PyInstaller sidecar + MSI bundling `build/seed.db`) and **1B.3** (Windows smoke test + handoff dry-run) can finally be built. Packaging is no longer "deferred indefinitely" — it's the sequenced end of the roadmap. Supersedes the standing "1B.2 can't be built on this Mac, deferred" note in `current-status.md`: still true on *this* Mac, but a Windows env is now planned.

- **Build the full Chunk C (C2 → C3 → C4).** Confirmed the trainer's real reimbursements *do* involve lump sums covering multiple periods and balances carrying forward, so the stateful reconciliation engine is genuinely needed (not YAGNI). Order: **C2** per-building threshold (2.9, small) → **C3** carry-forward (2.7) → **C4** lump-sum allocation (2.6).

- **Sequencing:** finish Chunk C on the Mac now (buildable today; the trainer sets up Windows in parallel), then package the full thing (Phase 2 included) via 1B.2/1B.3. The live-in validation continues throughout and is the gate before handoff. Ship includes Phase 2 rather than shipping a Phase-1-only v1 first (trainer's preference — reconciliation matters to the first handoff).

- **Scope discipline going forward:** each remaining item is a discrete slice with a clear DoD; resist inserting new features mid-Chunk-C unless they're validation-driven bug fixes.

**Reasoning:** The audit's real value was surfacing that we could build Phase 2 forever without ever shipping. Both calls resolve that: full Chunk C (because it's genuinely needed) with a concrete, committed path to the operator handoff behind it.

---

## 2026-07-14 — Reconciliation Chunk C: learnable deposit-payer → building attribution

**Context:** The trainer asked (objectively evaluated first) whether deposits that name a building should be tagged for easier reconciliation. Finding: the literal name-match already tags those, but real statements usually name the *management company* or a check number, not the building, so they fall to Needs-Review — the actual manual work. Built a learnable map (inserted before C2 at the trainer's request, since it targets that friction).

**Decisions:**

- **A learned `deposit-payer → building` map** (`deposit_attribution_map`, migration **0014**) sits *above* the literal name-match. Precedence at central ingest: **learned map → literal building-name match → Needs-Review**. The learned entry is the operator's explicit past intent, so it wins over the fuzzy match and, crucially, attributes deposits whose description names the payer, not the building.
- **`deposit_key(description)`** is the match key: lowercase, drop digits (check numbers/dates vary) and punctuation, collapse whitespace. It returns **None** when only generic bank noise remains (ach/credit/eft/…), so a bare "ACH CREDIT 12345" can never over-match every deposit — the key must carry real payer text. This is the safety guard against a too-greedy rule.
- **Taught from the existing manual-override path** (single + bulk): when the operator assigns a central deposit to a building in the grid, `central.learn_and_propagate_deposit` upserts the payer→building entry and **back-fills** other not-yet-assigned deposits from the same payer (returned as `also_updated` so the grid updates in place). No new "make a rule" step — it learns from the assignment the operator was already making.
- **Visible + editable** in the Reconcile tab ("Learned deposit attributions": re-point the building, or forget — which reverts that payer's deposits to Needs-Review). This satisfies the house rule that matching logic must be user-visible, not hardcoded (the old `match_building` bent that; the learned layer is fully exposed). Shipped in the seed (`KEEP_TABLES`), like the learned vendor map.
- **Scope kept honest** (per the objective analysis): this strengthens the **reimbursement side only**. It does not tag charges — those are still tagged on the card side in the workspace. A deposit's payer tells us a reimbursement arrived *for* a building, not which charges it covers.
- **Safety preserved:** the map only grows from explicit operator confirmations; anything uncertain still lands on Needs-Review rather than being guessed green.

**Reasoning:** On real data the literal name-match misses most deposits; a payer-keyed learned map (taught for free from the assignment the operator already does) removes that recurring manual step, and keeping it editable + review-gated keeps it safe and honest. Verified: 177 pytest (deposit_key normalization + noise guard, learned-map-wins-at-ingest, teach-and-backfill from override, CRUD re-point/forget→Needs-Review), migration 0014 applies on a real SQLCipher DB, `tsc` + `vite build` clean. Next: back to **C2** thresholds (2.9), then C3 carry-forward (2.7), C4 lump-sum (2.6).

**Follow-up (2026-07-15):** the deposit map is taught by assigning a deposit in the Workspace grid — but the grid's account tabs came from the credit-card-only list, so the central account had no tab and its deposits were only reachable under "All accounts" (and auto-matched ones are hidden by the default review filter). The trainer couldn't find the statement. Two fixes:
- **Central grid tab:** the Workspace grid now fetches the central account and shows a dedicated **🏦 <central> tab** (the list endpoint never excluded central rows — only the tabs did).
- **In-Reconcile attribution queue (the real UX fix):** a **"Deposits to attribute"** section in the Reconcile tab (`GET /api/reconciliation/unmatched-deposits` → central deposits still on a sentinel cost center) lists each unmatched deposit with an inline **"assign to building"** dropdown. Assigning runs the *normal* transaction override (`PATCH /api/transactions/{id}`), so it attributes the deposit **and** teaches the payer→building map **and** back-fills siblings — no trip to the workspace. `ImportPanel` gained an `onImported` callback so the Reconcile tab auto-refreshes the queue + rules after an import or an assignment. Verified: 178 pytest (unmatched-deposits filter: central deposits on a sentinel only, excludes attributed/debits/card rows), `tsc` + `vite build` clean.

---

## 2026-07-13 — Reconciliation Chunk C begins: idempotent runs + CSV-coverage gating (slice C1 / 2.4)

**Context:** Browser-testing reconciliation surfaced two real issues — pressing "Run reconciliation" repeatedly stacked identical runs, and there's no way to attribute charges from the Reconcile tab (that's done in the Workspace grid; the Reconcile tab only aggregates). Confirmed reconciliation is partially built (chunks A+B); the trainer chose to finish **Chunk C** (2.4/2.6/2.7/2.9). Building it as small tested slices; this is **C1**.

**Decisions:**

- **Runs are idempotent per window.** `compute_and_persist_run` now upserts by `(window_start, window_end)`: re-running an identical window updates that run in place (its per-entity results are recomputed) instead of inserting a duplicate. Fixes the "multiple identical runs" the trainer hit. (Windows that differ at all are still distinct runs — the intended snapshot history.)

- **CSV-coverage gating (slice 2.4).** Before a run, every **active** account (credit cards + the central account) must have imported `source_files` covering `[window_start, window_end + lag_buffer_days]` — an un-imported month could hide building charges or a reimbursement. `reconcile.coverage_gaps()` returns the specific missing date ranges per account. The frontend calls `POST /api/reconciliation/coverage-check` before running and, if there are gaps, shows them and offers **"Run anyway"**; `POST /api/reconciliation/runs` enforces the gate as a backstop (409) unless `ignore_coverage=true`. Inactive accounts (e.g. the synthetic historical bucket) are ignored. Chosen the check-then-confirm flow over a hard block so the operator keeps control (the architecture says "block", but a reviewable override is friendlier and still safe — nothing runs silently on incomplete data).

- **Clarified the reconciliation model for the trainer (no code):** charges are tagged to buildings in the **Workspace grid** (rules or manual), central deposits auto-attribute to a building by name-in-description (unmatched → Needs-Review), and a *run* only **aggregates** what's tagged per building per window. There is deliberately no tagging UI in the Reconcile tab. (This is why "I can't assign cost centers there" — by design; it happens in Workspace.)

**Reasoning:** C1 tackles the two things the trainer actually hit, and 2.4 is the natural foundation for the rest of Chunk C. Verified: 173 pytest (idempotency, coverage gaps incl. partial + lag-buffer, block-then-run-anyway), `tsc` + `vite build` clean. Remaining Chunk C: **C2** thresholds (2.9), **C3** carry-forward (2.7), **C4** lump-sum allocation (2.6).

---

## 2026-07-13 — Import accepts .xlsx natively; robust CSV parsing (line endings + non-CSV rejection)

**Context:** Browser-testing the Reconcile tab surfaced two bugs and a product gap. The reimbursement statement was an Excel `.xlsx`.

**Decisions:**

- **`parse_csv` is now line-ending agnostic.** A bare-CR (`\r`, old-Mac / some bank exports) file raised *"new-line character seen in unquoted field"*. Fixed by handing newline handling to the csv module (`io.StringIO(text, newline="")`), which accepts LF / CRLF / bare-CR and still honors newlines inside quoted fields.

- **A non-CSV binary file is rejected with a clear message instead of parsed into garbage.** Dropping an `.xlsx` into the CSV import used to turn the file's raw bytes (its `PK…[Content_Types].xml` zip header) into a bogus column — and was the real cause of the "newline" error above. `parse_csv` now detects binary (zip/`.xlsx` magic, `[Content_Types].xml`, NUL bytes, or a high density of Unicode replacement chars from a bad decode) and raises a friendly *"…Save As / Export to .csv…"* error, surfaced as a 422 (preview/import) or inline `mapping_error` (live preview).

- **The operator import accepts `.xlsx` natively (chosen over "make them convert to CSV").** Better for a non-technical operator whose bank exports Excel — no monthly convert step. Implementation keeps a **single import path**: the frontend sends an `.xlsx` as base64 (like the Historical tab), and the backend converts the workbook's **first sheet** to CSV text (`xlsx_to_csv_text`, reusing the openpyxl reader) at the endpoint boundary, then runs the *identical* mapping → live-preview → normalize → dedupe → insert path. `content_b64` is an optional field on the preview / import / preview-rows request bodies alongside the existing CSV `content`. Applies to both credit-card and central/reconcile imports (shared `run_ingest`). **First-sheet assumption** (bank statements are single-sheet); multi-sheet workbooks with data elsewhere would need sheet selection later. Legacy binary `.xls` is *not* supported (openpyxl can't read it) — it falls to the "save as CSV" message.

**Reasoning:** Converting `.xlsx` to CSV text at the boundary means a spreadsheet is just another input to one well-tested path, rather than a parallel importer. The binary guard is defense-in-depth for any other non-CSV drop. Verified: 167 pytest (line-ending matrix incl. bare-CR, binary rejection, `.xlsx` preview + import lands signed rows), `tsc` + `vite build` clean.

---

## 2026-07-13 — Preview shows resolved category + cost center; historical cost-center column overlay

**Context:** Follow-up after testing the live preview: it should show the **category** (and cost center) each row will get, not just the normalized fields; and the historical import should let the trainer **map a cost-center/person column** (like the existing Category overlay).

**Decisions:**

- **The dry-run preview now runs the real cascade (read-only) and shows the resolved category + cost center per row.** Both `preview-rows` endpoints load rules/learned-map/geography/sentinels and call `categorizer.categorize` (network-free — the Claude layer is a separate opt-in post-step, so preview never makes a paid call), then apply the same historical overlays. So the preview shows the actual tags import would assign. This dropped the "no categorization" property of the earlier dry-run in favor of accuracy, which is what the trainer wanted to see. New columns in the shared `LivePreview` table: Category, Cost center.
  - **Overlays are resolved read-only in the preview** — an unknown category shows as `"<label> (new category)"` and an unknown cost center as `"<label> (no match)"`; neither is created during a preview (only a real import creates the inactive category proposal). The historical preview also takes the sheet's target `account_id` so the cascade's card-default layer matches import.

- **Historical import gains a cost-center/person column overlay**, mirroring the Category overlay: `HistoricalMapping.cost_center`, resolved by a new `_CostCenterResolver`. **Match-only, never creates** — a label is matched (case-insensitively, by name or slug) against the *existing* people/buildings; an unrecognized label is left to the cascade rather than auto-minting a cost center, because cost centers are a controlled set defined in setup (unlike categories, which have a proposal/review flow). A matched overlay tags the entity axis green (`entity_source='historical_seed'`) — it's the trainer's explicit attribution, not an inference. Unmatched labels are collected (available for future surfacing). Auto-suggested from a column named cost center/person/entity/building/property.
  - To keep preview == import, `_build_txn`'s entity tagging and the preview share the same resolver + overlay logic.

**Reasoning:** Showing resolved tags makes the preview answer the real question ("what will each row become?"), and the cost-center overlay lets historical data carry its own who/which-building attribution the same way it already carries categories. Match-only cost-center resolution is the conservative choice — importing a spreadsheet should never silently create new people or buildings. Verified: 164 pytest (added cost-center-overlay-persists incl. unmatched→sentinel, and preview-shows-overlays-without-creating), `tsc` + `vite build` clean, and an endpoint-level smoke of both preview routes. Not yet clicked through in a browser.

---

## 2026-07-13 — Live import preview (normalized dry-run) + notes-column import

**Context:** Two trainer-requested import improvements: (1) the column-mapping preview should update **live** as options change, and (2) a **notes** column should be importable onto the transaction's editable notes field (added to the grid earlier).

**Decisions:**

- **Live preview is a backend dry-run, not a frontend re-derivation.** A new `preview-rows` endpoint on each path (`POST /api/accounts/{id}/imports/preview-rows`, `POST /api/historical/preview-rows`) runs the *real* normalizer over the first ~10 rows and returns the normalized result (signed amount, parsed dates, merchant, location, notes) with **no writes, no dedupe, no categorization**. The frontend calls it **debounced (350ms)** as the mapping/flip-sign changes. Chosen over replicating amount-sign/date/merchant/location parsing in TypeScript — that logic is the ingestion layer's single source of truth (house rules: clean ingestion abstraction), and duplicating the sign convention is exactly the kind of drift that would make the preview lie. Reusing the normalizer guarantees **preview == import**.
  - To share the normalizer without drift, the historical path's `_build_txn` was refactored to call a new `_normalize_fields` helper; the dry-run preview calls the same helper. The CSV path already had a reusable `_normalize_row`.
  - A partial, mid-edit mapping returns a friendly `mapping_error` (e.g. "missing required field: amount") instead of a 422, so the UI shows it inline; per-row parse failures come back as `row_errors` (line + reason). A lenient `PreviewMappingIn` (all fields optional) backs the CSV preview so a half-filled mapping never 422s.
  - **Tradeoff accepted:** the whole file (CSV text / base64 workbook) is re-sent on each debounced change. Fine for a single-user localhost app with statement-sized files; revisit only if a very large workbook makes it sluggish.

- **`notes` is a first-class optional mapping field** across both paths — `FieldMapping`/`HistoricalMapping`, the normalizers (`_normalize_row` / `_normalize_fields` read the cell → `Transaction.notes`), the API mapping models, and both mapping forms (a "Notes (optional)" `ColPicker`). Auto-suggested **conservatively**: a column literally named `notes`/`note`/`comment(s)` — deliberately **not** `memo`, which banks use for the description. No migration needed (the `transactions.notes` column already exists from migration 0013).

- **The raw sample-rows preview was replaced by the normalized live preview** in both panels (the column pickers already show the raw header names, and the normalized view is strictly more informative — it shows what actually lands). Shared UI + debounce hook live in `components/common/LivePreview.tsx`, reused by both panels.

**Reasoning:** The dry-run endpoint is the small, correct primitive: it makes the preview trustworthy (same code path as import) and keeps all normalization in one place. Notes-import is mechanical plumbing that rides the same mapping/normalize path. Verified: 161 pytest green (8 new — notes persists on both paths, preview normalizes/flips/reports errors), `tsc` + `vite build` clean. Not yet clicked through in a browser.

---

## 2026-07-08 — Backend performance audit: hot-path indexes + SQL-side aggregation

**Context:** A backend audit for data bottlenecks. The API and ingest layers were already clean (single `GROUP BY … → dict` count lookups, one-time key/rule preloads — no N+1). Two classes of inefficiency remained, both of which worsen as the `transactions` table grows over the live-in period.

**Decisions:**

- **Added indexes on the transaction columns the reporting surfaces filter/join on** (migration `0012`, mirrored onto the models with `index=True`): `transactions.cost_center_id`, `transactions.source_file_id`, `transactions.categorizer_ref_id`, `transactions.entity_ref_id`, and `transaction_events.transaction_id`. Only `posted_date`, `account_id`, `flag_color_effective`, and `dedupe_key` were indexed before, so dashboards/reconcile/dock/Why-panel each scanned the whole table. `cost_center_id` is the highest-value one (filtered by dashboards, reconciliation, and the dock). Pure-additive DDL — no behaviour change, verified by `EXPLAIN QUERY PLAN` now showing `SEARCH … USING INDEX`.

- **Rewrote three reporting functions to aggregate in SQL instead of looping in Python.** `dashboards.entity_summaries` and `reconcile.compute_and_persist_run` each ran one query *per* cost center / building and summed the rows in Python (an N+1 that also hauled every row into memory); both are now a single `GROUP BY cost_center_id` with conditional `SUM`/`COUNT`/`MAX`. `dock.overdue_recurring` ran ~2 queries per recurring rule (past matches + coverage); it now does one batched match-date query (bucketed per rule in Python) plus one grouped per-card coverage query. Outputs are byte-for-byte identical — the tricky semantics (exclude pre-reconciliation dates from the business tally, count only money-out for personal spend, skip idle buildings, coverage-aware overdue) are all expressed in SQL. Guarded by the existing 152 tests.

- **Tier-3 polish, done in the same session:**
  - **Wired up the previously-unused indexed `flag_color_effective` generated column.** It's now declared on the `Transaction` model via SQLAlchemy `Computed(..., persisted=True)` — so the model-built *test* schema has it too, not just the migration-built prod schema — and the grid flag filter, the dock flag-counts, and `dock.entity_groups` now filter/group on that one indexed column instead of recomputing the effective colour from the two raw (unindexed) sub-flags. The operator's default "review" view is expressed as `flag_color_effective IN ('yellow','red')` rather than `!= 'green'` because SQLite uses an index for `IN` but never for `!=` (the column only ever holds those three values, so they're equivalent). `EXPLAIN QUERY PLAN` confirms both the review view and selective flag filters now `SEARCH … USING INDEX`. `_serialize` still computes the effective colour in Python so an in-flight edit shows without a DB refresh. Chosen over *dropping* the index — the column + index already existed and are genuinely useful; the only thing missing was using them.
  - **`entity_detail` now selects only the ~7 columns it aggregates** (not the full row incl. description text) and computes the business sparkline in a single moving-pointer pass instead of re-summing every transaction at all 13 weekly breakpoints.
  - **Added `PRAGMA busy_timeout = 5000` in `db.py`** so a momentarily-locked DB waits and retries instead of raising "database is locked" immediately (e.g. the seed.db export's read connection or a WAL checkpoint briefly contending). The single-shared-connection `StaticPool` design is unchanged (still the right call for a single-user local app); this is just hardening.
  - *Observed while verifying:* SQLite only uses these indexes for the selective cases once it has stats — a one-time `ANALYZE` (e.g. wired into unlock) would help the planner on real data. Left as a future nicety.

**Reasoning:** The indexes are the cheapest large win — no logic risk, and they compound as data grows. The aggregation rewrites push summation into SQLite (which is what it's for) and remove the per-entity N+1, so a dashboard/reconcile load stops being O(entities × table scan). Both changes are internal — no API shape or behaviour change — so nothing downstream (frontend, tests) had to move.

---

## 2026-07-07 — Reconciliation chunk B (formal runs + report) + mid-session-lock fix

**Decisions:**

- **A run persists per-building results but computes them from the same signed amounts the dashboard already uses.** `outstanding = charges − reimbursements` where charges = money-out magnitude and reimbursements = money-in magnitude for the building's transactions in `[window_start, window_end]`. This is the dashboard tally (§8.2) decomposed into its two halves, so a run over "all time since reconciliation start" agrees with the dashboard tally by construction — no second source of truth for "what's owed". The `reconciliation_entity_results` rows are a **snapshot** (for history / carry-forward / lump-sum in chunk C), not a competing computation.

- **Reconciliation is per-building (business cost centers), sentinels and personal entities excluded.** The reimbursement flow is management-company→family-per-building; people aren't reconciled against a counterparty, and `Needs-Review`/`Unassigned-*` are holding pens, not real entities. Idle buildings (no window activity) are omitted from a run's report to keep it focused (carry-forward in chunk C will re-introduce buildings with prior balances).

- **A run is computed synchronously on create (status `completed`); `lag_buffer_days` + a draft/blocked lifecycle are stored but inert until chunk C** adds CSV-coverage gating (a run should refuse/flag when an account lacks imported data covering the window + lag). Storing the columns now avoids a migration later.

- **The report drills down by recomputing from the window, not by persisting transaction links.** `entity_transactions(run, cost_center)` just re-queries the window — cheaper than a join table and always consistent with edits. (If lump-sum allocation in chunk C needs to *pin* which deposit settled which charge, that gets its own table then.)

- **Mid-session DB lock (423) now re-prompts for the passphrase.** Editing backend files with `make dev` running restarts uvicorn (`--reload`), dropping the in-memory passphrase → the DB locks → the still-open frontend surfaced raw 423s (the trainer saw this on the Historical tab). Fix: `api.ts` dispatches a `recon:db-locked` window event on any 423; `PassphraseGate` listens and re-checks auth status, re-showing the unlock gate. Chosen over auto-reloading the page (which would lose in-progress form state) — the gate remounts children only after a successful re-unlock. This is the general fix for the long-standing "DatabaseLocked can fire mid-session" note.

**Reasoning:** Chunk B turns the running tally into an auditable, savable artifact (a run you can revisit and drill into) without inventing new financial math — it reads the same transactions the dashboards do. The lock fix removes a real papercut that will recur throughout the live-in period whenever the backend restarts.

---

## 2026-06-21 — Phase 2 pulled ahead of slice 1B.2; reconciliation chunk A (central account + deposit attribution)

**Context:** After 1B.1, the plan's next item was slice 1B.2 (Tauri + PyInstaller + Windows MSI packaging). The trainer chose, instead, to build **Phase 2 reconciliation** (the bank-vs-credit-card comparison they'd asked for twice).

**Decisions:**

- **1B.2 is deferred; Phase 2 is pulled forward.** Two concrete reasons beyond the trainer's preference: (1) **1B.2 can't be built or verified on this Mac** — no Rust/Cargo/Tauri CLI/PyInstaller installed, and the Windows MSI (Wix) only builds on Windows; the slice's own DoD requires a Windows VM. (2) It's **pure packaging, premature** until Phase 1A categorization is validated on real data (the plan gates 1B behind the live-in period). Reconciliation, by contrast, is a feature the operator needs and is fully buildable on Mac. When packaging is wanted, 1B.2 needs a Windows environment.

- **Reconciliation reuses the existing per-entity running tally instead of new math.** The dashboards (1A.11) already compute each building's tally = signed sum of charges (negative) + reimbursements (positive) since `reconciliation_start_date` (§8.2). So chunk A's whole job is to **get reimbursement deposits in and attributed to buildings** — then the existing tally *is* "what's outstanding." No duplicate reconciliation arithmetic; the formal run/report objects (chunk B) will read the same transactions.

- **`run_ingest` was refactored to inject the per-row classifier + source + post-step**, defaulting to the exact existing credit-card cascade (verified unchanged by the existing ingest/imports/transactions tests). The central account injects deposit attribution and `source='csv_central'`. Chosen over a separate copy of the ingest loop so there's **one** dedupe/source-file implementation (the fiddly part) — duplicating it risked subtle dedupe drift between the two paths.

- **A generic adapter** (`bank='generic'`, `flip_sign=False` — trust the CSV's signs) covers the central bank account and any other bank without a dedicated adapter. Bank statements use money-in-positive / money-out-negative, which already matches our internal convention.

- **Deposit attribution (§2.2):** a deposit (amount > 0) whose description contains exactly one building's name/slug → `Reimbursement` category + that building (green); zero or ambiguous matches → `Needs-Review` (red). Non-deposit central rows → sentinels, so a stray bank fee never skews a building's tally. New source value `central_deposit` (extends the §2 enum, like `historical_seed`). The `Reimbursement` category is lazily created (active) on first central import rather than seeded globally, keeping it scoped to reconciliation users.

- **At-most-one central account** is enforced by a partial unique index (`uq_one_central_account`, migration 0010 + declared on the model so the in-memory test harness enforces it too), with an app-level 409 as the friendly guard. "Exactly one" can't be a pure constraint, so the row is created on demand via `POST /api/accounts/central`.

- **No new reconciliation tab for the import itself — `ImportPanel` is reused, pinned to the central account** (new optional `account` prop: no card dropdown, bank-statement copy). The new **Reconcile** tab handles central-account setup + hosts that pinned import; it's where chunk B's run/report UI will live. Avoids duplicating the proven preview→mapping→dedupe→result UI.

**Reasoning:** Chunk A delivers the trainer's actual ask (compare deposits against charges, see per-building outstanding) with the least new surface by leaning on what's already built and tested — the dashboard tally and the ingest pipeline. The formal reconciliation-run objects, coverage gating, lump-sum allocation, and carry-forward (§10 2.3–2.9) are the follow-on chunks B and C.

---

## 2026-06-21 — Slice 1B.1 (foundation): historical Excel import

**Context:** First chunk of slice 1B.1 (architecture §8 / §9B). 1B.1 is the historical-Excel import — a dev/training tool, not shipped. The slice has four parts: (1) import historical rows, (2) derive canonical categories from the historical category column with a variant-merge review, (3) seed the learned vendor map from frequent (merchant, category) pairs, (4) export the slimmed `seed.db`. This session built **part 1 (the foundation)**; parts 2–4 are the follow-on chunks.

**Decisions:**

- **Started 1B.1 before the "live in the app for several weeks" gate** (§9B / current-status said to validate 1A on real data first). Rationale: 1B.1's first three parts are *not* packaging — importing history, deriving categories, and seeding the learned map **materially improve the categorization quality that the live-in period is meant to validate** (more history → a better learned map → fewer sentinels). Only part 4 (`seed.db` export) is purely distribution. So pulling 1B.1 forward serves validation rather than jumping ahead of it. (The trainer also explicitly chose "continue with the next slice" when offered the Phase-2 reconciliation alternative.)

- **Delivered in chunks.** The foundation (upload → per-sheet column mapping → import as `excel_historical`, with the historical category overlaid) is a complete, tested, committable unit. Category-variant review/merge (§8.1 step 4), seed-rule generation (step 5), and the `seed.db` export (§8.4) are explicit follow-on chunks. Matches "fewer, well-explained changes over many opaque ones".

- **Consolidated historical rows hang off a synthetic, inactive "Historical (consolidated)" account.** `transactions.account_id` is NOT NULL, but an all-cards consolidated sheet has no specific card. So a single `Account(kind='credit_card', bank='historical', is_active=False)` is auto-created on first consolidated import and referenced via a **null `account_id`** in the API (the wizard's "Attribute to" dropdown defaults to it; a real card can be chosen instead for a single-card sheet). `is_active=False` keeps it out of the operator's CSV-import card picker. Cleanest way to honor NOT NULL without a schema change; historical rows are stripped from `seed.db` anyway (§8.4).

- **The historical category column is overlaid on the cascade and creates inactive proposals.** When a sheet maps a "Category" column, each non-empty label is resolved to a Category by slug, **creating it as `is_active=False, proposed_by='historical_seed'` if new** (one proposal per distinct raw spelling — so "Groc"/"Groceries" become separate proposals that part 2 will offer to merge). The transaction's `categorizer_source` becomes `'historical_seed'`; the flag is **green** when the label maps to an existing *active* category, **yellow** for a fresh proposal (pending approval, per §2.1). This extends the documented `categories.proposed_by` enum (was NULL|`claude_api`|`user`) with a third value `historical_seed` so part 2 can query exactly the historical proposals. `categorizer_source='historical_seed'` and `source='excel_historical'` were already in the §2 enums.

- **Excel is uploaded as base64** (binary), symmetric with the CSV import's text payload — keeps the JSON contract simple for a single-user local tool. Read with openpyxl `read_only=True, data_only=True` (streams large workbooks; returns cached values, not formulas). Like `parse_csv`, the **first non-empty row is treated as the header row** (a decorative title row above the headers has the same limitation as in a CSV — the trainer eyeballs the per-sheet sample before importing). Each sheet is mapped independently (§8.3, year-to-year variation), with a per-sheet `flip_sign` toggle for the amount convention. Dedupe is account-scoped (same SHA-1 key as CSV; reference-or-occurrence discriminator), so re-importing a workbook is a no-op.

- **The Claude API fallback is deliberately NOT run on historical import.** It's a bulk path over potentially thousands of old rows; the AI fallback stays opt-in for live ingest only (per the 1A.9 cost-safety decision). Historical rows that don't hit a rule/learned/historical-category simply land on sentinels — expected, and exactly what part 2/3 then clean up.

**Reasoning:** The foundation's job is to get history *in* — correctly signed, deduped, and carrying the trainer's own category labels — so the higher-value follow-on chunks (variant merge, rule seeding) have data to work on, and so trends/dashboards become useful immediately. Every choice above avoids a schema migration (no new columns) and reuses the existing normalize + categorize pipeline, keeping the dev tool a thin layer over proven code.

**Part 2 (built same session) — canonical category review (§8.1 step 4):**
- **Fuzzy variant matching is `difflib` ratio + prefix + plural-normalize, threshold 0.82** (`historical.py._similarity`). Pragmatic and dependency-free (difflib is stdlib). Prefer merging into an existing **active** category; else cluster onto the bigger sibling proposal; else activate. The trainer reviews/overrides every suggestion, so a heuristic (not perfect matching) is the right cost/benefit.
- **Apply is two-pass (activations, then merges) and a merge auto-activates a still-inactive target.** This lets the grouped one-pass flow work — "merge Groc into Grocery, merge Groceries into Grocery" activates Grocery automatically as the canonical. A merge re-points the proposal's **transactions + learned-vendor-map + rules + geography rules** before deleting it (so no dangling FK and the learned map follows the consolidation).
- **`activate` clears `proposed_by`** (the category becomes canonical, no longer a proposal) and assigns a real `sort_order`. `skip` leaves the proposal inactive for a later pass (non-destructive — the simplest safe default; no "reject/delete" action in this chunk).
- **The review reuses the existing reassign semantics**, not a new edit path, and lives in the same Historical tab as a "Step 2" section (the §8.1 wizard framing) rather than bolting onto the Categories panel.

**Part 3 (built same session) — seed-rule generation (§8.1 step 5):**
- **Seeds the learned vendor map, not the rules table.** §8.1 step 5 says "write a row to the learned vendor map", and the map is exactly the right home: it's the auto-grown merchant→category layer whose confidence already encodes occurrence count. So a historical seed is indistinguishable from a confirmation the operator would have made — it just front-loads the learning. (One-off/recurring `categorization_objects` stay hand-authored.)
- **One category per merchant (the map's key), so propose the *dominant* category.** A merchant historically tagged with several categories surfaces its highest-count one, with a `distinct_categories` flag so the trainer sees it was ambiguous. `occurrence_count` is stored as the real historical count, so the cascade's yellow→green-at-3 threshold reflects the evidence honestly.
- **Only canonical (active, non-sentinel) categories seed**, and already-mapped merchants are skipped — so Step 3 runs *after* Step 2, never overwrites existing learning, and never seeds onto a category the trainer hasn't blessed. Default `min_count=3` (matches §8.1), tunable; top-50 by count (matches "review the top-50").
- **No new tables.** Reuses `learned_vendor_map` and `categorizer.merchant_key`/`learned_confidence` — the seed is just a bulk-write of what the live confirm path already produces, so live and seeded entries behave identically downstream.

**Part 4 (built same session) — seal `build/seed.db` (§8.4):**
- **Copy via SQLCipher `sqlcipher_export`, then slim the copy.** A dedicated read connection to the working DB file (`settings.db_path`) `ATTACH`es a fresh `build/seed.db` keyed with the same dev passphrase, `SELECT sqlcipher_export('seed')` writes a full keyed copy, then the slim DELETEs + `VACUUM` run on the copy. The trainer's working DB is never modified. Reading from a separate connection (not the app's pooled one) keeps the live connection undisturbed; reading committed WAL state is consistent.
- **db_state now retains the passphrase in memory while unlocked** (`current_passphrase()`), needed to key the encrypted copy (and the 1B.2 first-launch rekey). This is no weaker than before — the passphrase already lived in process memory inside the open engine/SQLCipher connection; it's cleared on `lock()`.
- **Strip vs keep, resolved against architecture line 740 (not just §8.4's list).** STRIP all `transactions` / `transaction_events` / `source_files` (the seed must contain **zero** transaction history — not only the `excel_historical` rows but the trainer's real CSV rows too, so the household's data never ships), plus transient `dock_snoozes` and the synthetic "Historical (consolidated)" account. KEEP categories, cost centers, **accounts** (the household's shared cards — "identities the operator already knows" per line 740, and needed to import on day one), `csv_column_mappings`, rules + recurring expectations, geography rules, the learned vendor map, settings, and **secrets** (the API key — line 814 explicitly preserves it). §8.4's keep-list is treated as illustrative; accounts/column-mappings are kept because the operator needs them and they'd otherwise dangle FK references from kept rules.
- **The slim logic (`_slim_connection`) is split out to take a plain DBAPI connection** so it's unit-tested against ordinary sqlite, while the encryption/copy path (which needs real SQLCipher) is covered by an HTTP/`sqlcipher3` smoke test. `build/seed.db` is gitignored and re-encrypted under the operator's own passphrase on first launch (1B.2).

**Slice 1B.1 is now feature-complete** (parts 1–4). The dev/training tool: import historical workbooks → canonicalize categories → seed the learned map → seal the shippable `seed.db`.

---

## 2026-06-21 — Slice 1A.11: per-entity dashboards (last Phase 1A slice)

**Decisions:**
- **A dedicated "Dashboards" top-nav tab** (left entity list + right detail pane), rather than folding it into the Rules per-entity view (§5.1). Cleaner for a spend/tally view; the rules-attached-to-entity cards (§5.4) are deferred (see below).
- **Lightweight inline SVG/CSS charts** — a polyline sparkline and a horizontal stacked bar — instead of adding a charting dependency. Keeps the bundle lean and matches "fewer dependencies".
- **Business running tally = signed sum since `reconciliation_start_date`** (house-rules invariant; negative = owed, positive = overpaid), with a 90-day weekly cumulative sparkline. Pre-reconciliation transactions are excluded from the tally (§8.2). The Phase-2 "out of expected range" red banner is **not** built (it's Phase 2).
- **Personal = spend-by-category over rolling windows 30d / 90d / 1y / All**, where "spend" is the magnitude of money-out (charges); credits aren't subtracted, so a bar reads as "what went out". Added an **All-time** window beyond the spec'd 30/90/365 so the view is useful even when the data isn't recent (windows are relative to *today*).
- **Aggregation is a pure module** (`app/dashboards.py`, `today` injectable) behind `GET /api/dashboards` (+ `/{id}`); sentinels are excluded from the dashboard list.
- **Deferred from §5.4** (not in this slice): the per-entity Recurring/One-off/Geography rule cards, the Notes editor, and deep-linking a recent-transaction row back to the grid. Recent activity is shown read-only. These are additive and can come later if wanted.

**Reasoning:** The slice DoD is the two headline metrics (business tally, personal category breakdown); those are built and tested with injectable `today`. The rules/notes cards are organizational niceties that don't change the financial picture, so they were dropped to keep the last Phase-1A slice focused. Windows-relative-to-today follows the architecture, with All-time added as a cheap hedge for historical data.

---

## 2026-06-21 — Rules tab: search + reorder is cosmetic (display-only)

**Decision (trainer's choice):** The Rules tab's three lists ("Your rules", "Location rules", "Learned from your confirmations") each get a **per-section search box** and **drag-to-reorder**. Reorder is **display-only** — it sets a new `sort_order` column (migration 0009) on `categorization_objects` / `geography_rules` / `learned_vendor_map` via `PUT …/reorder` endpoints, and the lists render in `(sort_order, id)` order. It does **not** affect matching: rule precedence is still specificity → priority (unchanged), and learned entries still match by exact merchant. Drag is **paused while a section's search filter is active**, because reordering a filtered subset can't express a stable order for the rows you can't see.

**Reasoning:** The trainer wanted to organize and find entries as the lists grow, not change matching behavior. The alternative — mapping drag to the rule `priority` field — would have made the order *partly* functional (priority is only a low-precedence tiebreak after amount-range and account-specificity), which is more confusing than useful, and has no meaning at all for the learned map (matched by merchant key). A uniform cosmetic order across all three lists is simpler to reason about and lets the learned list be reordered too. The small cost is one additive migration. Reuses the existing `SortableList` primitive + the categories/accounts reorder pattern, so it's consistent with the rest of the app.

---

## 2026-06-14 — Slice 1A.10: flag dock (overdue bills + snooze + rule preview); stale-queue dropped

**Decisions (two scoping calls made with the trainer up front):**

- **Overdue detection is coverage-aware, anchored on the bill's own history.** A recurring expectation is flagged overdue only when: (1) it has appeared before (a never-seen expectation can't be late), (2) one period past its last sighting is *covered by imported data* (so a month you simply haven't uploaded never raises a false alarm — the trainer's explicit choice), and (3) no matching charge landed in that window. Cadence comes from `frequency` (monthly/quarterly/annual; `custom` is skipped — no defined cadence), projected from the last match via `add_months`. Coverage = `max(source_files.coverage_end)` for the expectation's expected card (or all cards if none pinned). "Matching charge" = a transaction tagged by that rule (`categorizer_ref_id`/`entity_ref_id`), which is free since the cascade already stamps the ref. (Internal coverage gaps aren't checked in v1 — only that data reaches through the window; precise gap-awareness is a later refinement.) Lives in `app/dock.py`, `today` injectable for tests.

- **Stale-categorization queue (§3.6) was dropped; auto-apply stays.** §3.6 wanted rule edits to stop applying automatically and instead pool affected rows in a "stale" review queue. We kept the current one-click behavior (rule create/edit immediately re-applies to non-manual rows; manual edits are never touched) and did **not** build the stale queue. Reasoning: the §3.6 queue exists to prevent silently overwriting *reviewed* data, but our re-apply already preserves every `manual_user` axis, so the data it would protect is exactly the data we already protect — the queue's value is largely already delivered, and it's the most complex, most workflow-disruptive part of the slice. We spent the slice on higher-value dock work instead. This **supersedes** §3.6's "do not auto-recategorize on edit" for Phase 1A. (If an audit trail of "which rule version tagged this" is wanted later, revisit.)

- **Snooze is per dock entry, stored in a `dock_snoozes` table** (migration 0008), keyed by a stable `entry_key` (`recurring:<rule_id>`). Snoozed overdue entries are returned but marked `is_snoozed` (UI mutes them with an Unsnooze); an expired snooze auto-reactivates. Snooze offers 1 week / 1 month in the UI (open question #6's full "1d/1wk/1mo/pick-date" menu is deferred — these two cover the common cases).

- **The dock became an expandable surface** (§7.2): the always-visible strip keeps the red/yellow/green count chips + Review/All presets and adds an "⚠️ N overdue" toggle; expanding shows overdue bills (with snooze) and a per-entity red/yellow breakdown. Clicking an entity filters the grid to that cost center (new `cost_center_id` param on the list **and** flag-counts endpoints) with a clearable chip. Refreshes on a 60s client-side timer (§7.3).

- **Rule editor "test against the last 50"** (§5.2): `POST /api/rules/preview` dry-runs a rule's match grammar (reusing `categorizer.matches`) against the most recent N transactions and returns matched count + samples; the rule form shows it live (debounced). No persistence — pure preview.

**Reasoning:** The headline value of this slice is catching a bill that *stopped showing up* — and doing it without crying wolf about data you haven't imported, which is why overdue detection is coverage-aware and history-anchored rather than calendar-vs-today. Dropping the stale queue is a deliberate, reasoned deviation: our manual-edit preservation already delivers its core guarantee, so building it would be high-cost, low-marginal-value churn that also disrupts the trainer's one-click apply.

---

## 2026-06-13 — Slice 1A.9: Claude API fallback (both cascades)

**Decisions (the slice was scoped "full" with the trainer; three setup choices made up front):**

- **The API key lives in the encrypted DB, not a separate `secrets.enc` file.** A new `secrets` table (migration 0007) holds the Anthropic key; it's encrypted at rest by SQLCipher under the same passphrase, held in memory only while unlocked, and carried by the future `seed.db` export naturally. This is a deliberate, small refinement of the architecture's §12/§13.2 "separate secrets.enc file" wording — one encrypted store is simpler to manage and unlock than two, and §8.4 already treats "the secrets store" as part of the slimmed seed. The key value is **never** returned by the API (only `key_set` + a last-4 hint).

- **Default model = Sonnet 4.6, operator-switchable** (resolves open question #3). A Settings dropdown offers Sonnet 4.6 (default), Haiku 4.5 (cheapest), Opus 4.8 (most capable). Stored in `settings.claude_model`.

- **The AI layer is the *last* layer of each cascade and only fires on a genuine fall-through.** Category: recurring → one-off → learned → **Claude** → sentinel. Entity: recurring → one-off → geography → card default → **Claude** → sentinel. Tags are flagged by the model's confidence (≥0.9 green / 0.6–0.89 yellow / <0.6 red).

- **Cost-safety: Claude never runs silently in bulk.** Each call costs money, and a fresh statement with no rules could be hundreds of sentinel rows. So: (1) at **ingest** the AI fallback runs only when the operator has both set a key **and** turned on a `claude_auto_classify` toggle (default **off**); (2) **"Re-run rules" never calls the AI** — it re-applies user rules/learned/geography only; (3) a per-row **"Ask AI"** button (`POST /api/transactions/{id}/classify`, in the Why panel) is the always-available, explicit, one-row path (`force=true` — re-asks even a yellow guess, never overrides a manual edit). This satisfies the DoD ("upload a novel-merchant transaction → `categorizer_source = 'claude_api'`") via the toggle, while protecting a learning operator from a surprise bill.

- **The network is isolated behind a `Transport` so tests never call the API or spend money.** `claude_classify.py` splits into a thin `AnthropicTransport` (the real `messages.parse` call — structured output via a Pydantic schema, system prompt cached) and a `ClaudeClassifier` that holds all the testable logic (scrubbing, name→id mapping, proposal creation, confidence→flag, audit logging, transaction mutation). Tests inject a `FakeTransport`. The SDK is imported **lazily**; `build_classifier` returns `None` (graceful no-op) when no key is set or the SDK isn't installed, and any API/parse error inside a call abstains (falls through to sentinel) rather than crashing.

- **Security contract honored exactly (house-rules §Security).** A single scrubber (`app/scrub.py`) strips card last4 masks (`XXXX1234`/`*1234`/`····1234`), long digit runs, active family-member names, and account display-name identifiers from `description_raw` and `merchant`, then sends only the enumerated permitted fields. **Personal cost-center identity is never sent** — the entity call sees only `personal` and anonymized business labels (`Building-1`, …); a `personal` verdict resolves locally to the `Unassigned-Personal` sentinel (which family member stays a local geography/card-default/manual decision). Every call's scrubbed request + response is logged to a `claude_api` `transaction_event` for the audit trail and the Why panel.

- **New-category proposals are created `is_active=false`, never auto-activated** (§Rules-are-user-facing). If Claude proposes a category outside the canonical list, the row is tagged with a new inactive `proposed_by='claude_api'` category (yellow, with an "approve it in Categories" explanation); the operator activates it in the Categories panel. The canonical list is otherwise enforced by instructing the model to copy a name from the provided list.

**Reasoning:** The hard constraints here are *security* (a strict, enumerated payload — so one chokepoint scrubber, and personal identity never leaves) and *cost* (a paid call per transaction — so opt-in/explicit, never silent-bulk). Isolating the network behind a transport keeps the whole thing unit-testable without a key or spend, and lazy import + abstain-on-error means the app runs fine before `make setup` installs the SDK and degrades gracefully if a call fails.

**Note:** `anthropic` was added to `backend/pyproject.toml`; **run `make setup`** (or `pip install -e backend`) before exercising AI features live.

**Follow-ups (same day, trainer feedback during testing):**
- **Confirmation is strictly per-axis, in bulk too.** Added a bulk confirm (`POST /api/transactions/confirm-bulk`, per-axis `category` / `cost_center` flags; grid toolbar "Confirm current: ✓ Category / ✓ Cost center"). The trainer's concern — that confirming a *category* might lock or learn a *cost center* — is structurally prevented: the learned vendor map is category-only (cost center is never auto-learned, decision 2026-06-09), and confirm acts only on the axis you choose. So "Uber → (always) the same category, but different cost centers per ride" works: bulk-confirm the category across all Uber rows (learns the category once), then assign cost centers separately. Single-row confirm already had the `ConfirmBody{category, cost_center}` axes; the bulk path shares the same `_apply_confirm` helper.
- **"Ask AI" failures are legible.** The 400 the trainer hit was the no-key guard. The classify endpoint now returns distinct messages for *no key* vs *SDK not installed*, and a 502 (not a silent success) when a forced call returns nothing — `classify_txn` returns a `ClassifyOutcome{changed, errored}` so the caller can tell "nothing to do" from "the request failed."

---

## 2026-06-10 — Slice 1A.8: location parser + geography cascade layer + setup-wizard seeding

**Decisions:**

- **The location parser is a conservative heuristic that errs toward a miss, never a wrong city.** US bank descriptions concatenate merchant + (optional store number) + city + state with no reliable delimiter, so perfect city segmentation isn't solvable. The parser (`app/ingest/location.py`) looks only at the *trailing* location, recognizes the state as a 2-letter code **or** full name, and takes the city as the run of UPPERCASE words before it (capped at 3, stopping at any mixed-case/digit token). Crucially it also **strips a known merchant prefix first** (we already extract the merchant), which turns the real BofA shape `"WHOLE FOODS MKT SAN FRANCISCO CA US"` (merchant `"WHOLE FOODS MKT"`) into a clean `"SAN FRANCISCO", "CA"`. When unsure it *over-captures* (e.g. `"SOME SHOP BROOKLYN"`), which simply fails to match any rule's city/variant set → the row falls through to card default/sentinel. A miss is safe; a false match would mis-attribute money, which this avoids. State normalization (`NY ↔ New York`, 50 states + DC) lives **only** in the parser, done once at ingest — a rule's `match_state` is always a 2-letter code.

- **State normalization is the parser's job; cities use variants + case-insensitive matching.** Geography rules carry a canonical `match_city` plus a JSON list of accepted `match_city_variants` (e.g. New York also accepting NYC / Brooklyn / Manhattan / Queens / Bronx). The categorizer matches `parsed_state == match_state` (or the rule sets no state) AND `lower(parsed_city) ∈ lower({match_city} ∪ variants)` (or the rule sets no city). A rule with neither city nor state never matches (it would attribute everything).

- **Geography slots into the entity cascade as layer 3: rule > geography > card default > sentinel** (§3.2). It runs *after* the category cascade so a category-conditioned rule (`NYC + Travel → Joint`) can fire, and it is **always at-most-yellow** — location is an inference the operator reviews, never silently confirmed (house rules). `categorize()` gained an optional `geo_rules` arg (defaults to none, so existing call sites/tests are unaffected). Most-specific wins: a rule that also conditions on category beats a location-only one (priority auto-computed from the number of conditions set; the operator can override).

- **Geography rules keep their own table + API; they are not merged into `categorization_objects`.** Their match shape is genuinely different (no vendor/amount/account grammar — they attribute *all* charges in a place), so `geography_rules` (built in migration 0001) gets its own `/api/geography-rules` CRUD and its own section in the Rules UI, surfaced alongside "Your rules" and the learned map. This continues the deliberate deviation logged 2026-06-08 (geography is a different shape on its own slice).

- **Location is parsed at ingest and back-filled lazily on re-run.** Fresh rows store `location_city`/`location_state` at import. Rows imported before 1A.8 (location always NULL) get parsed-and-stored the first time `_recategorize_one` touches them (i.e. on "Re-run rules", a card-default change, or learned-map propagation) — so adding a geography rule + clicking "Re-run rules" attributes existing statements with no re-import. Parsing is cheap and idempotent.

- **The setup wizard seeds geography rules.** People gained an optional home location (city / state / accepted variants) → a priority-1 "anything here → this person" rule; a new Overrides step seeds priority-2 category-specific rules (`NYC + Travel → Joint`). Seeding is idempotent (skips an equivalent existing rule), so re-committing setup doesn't pile up duplicates. Because the trainer's setup is already complete, these steps mainly serve a fresh setup / the eventual operator handoff; the trainer adds geography rules day-to-day from the Rules UI's now-enabled "Location-based rule" card.

**Reasoning:** Geography was the last categorization gap in Phase 1A (card defaults were pulled forward in 1A.7). The hard part is parsing messy free-text locations; making the parser conservative (miss-not-mis-attribute) keeps it honest given that wrong attribution moves money in the wrong tally. Keeping state normalization in one place and cities as operator-editable variants matches the house-rule that everything is user-facing and that location inference is always reviewable (yellow).

---

## 2026-06-10 — Confirming inferred tags, surfacing the learned map, and rule-creation affordances (1A.7 polish)

**Decisions (from hands-on use, all in the committed 1A.7 batch):**
- **Yellow needs an explicit confirm to go green.** An *inferred* tag (learned category, card default) is yellow and stays yellow even after the other axis is resolved — resolving one axis never auto-confirms the other. A **"Confirm as correct"** action (`POST /api/transactions/{id}/confirm`, button in the Why panel) stamps the current non-sentinel category/cost-center as `manual_user` / green in one click (confirming the category also teaches the learned map). A sentinel axis can't be confirmed — it must be set. This keeps "green = the operator vouched for it" honest while making acceptance one click.
- **The learned map is a first-class, editable surface.** The Rules tab is split into **"Your rules"** (`categorization_objects`) and **"Learned from your confirmations"** (the vendor map). Learned entries show merchant / editable category / tentative-or-confident / confirm count / tagged count, with **re-point** and **forget**; either re-applies to that merchant's non-manual rows. The operator can see and correct what the system inferred, not just what they authored.
- **Two ways to create a rule, because the bulk path was error-prone.** Besides the grid bulk "Also save as a rule" (kept), the Why panel gained a **"Save as a rule"** button that builds a one-off rule from a single row's merchant + current tags and applies it immediately. The bulk path was also hardened: the "save as a rule" checkbox is always toggleable (greying it out read as "broken"), the suggested pattern pops out on hover (it was truncated/unreadable), and **header "select all" respects the active filter** (`selectAll: 'filtered'`) so the operator can filter to one merchant, select all, and get a clean common pattern. (A flexbox `min-width:0` bug had also made the overflowing label text intercept clicks on the Apply button — fixed.)

**Reasoning:** Real use surfaced that the inferred-vs-confirmed distinction, while correct, wasn't actionable (no way to accept an inference) or visible (the learned map was invisible except in the Why panel), and that rule creation hinged on a fiddly bulk checkbox. These changes make the learning loop legible and the "turn this into a rule" intent reachable from a single row.

---

## 2026-06-09 — Learned vendor map: category-only, confidence-by-repetition, global key

**Decision (slice 1A.7):** The learned vendor map (`merchant_normalized → category`) is grown silently whenever the operator confirms a transaction's **category**. It is **category-only** — the cost-center/entity axis is never learned this way, because who/which-building is not merchant-deterministic (the architecture attributes entity via geography/card-default/rules/manual). Confidence is derived from `occurrence_count`: a single confirmation is **yellow** ("learned, worth a glance"), reaching **green** at the 3rd confirmation (`round(min(0.95, 0.7 + 0.1*(n-1)), 2)`). The map is keyed on `merchant_normalized` **globally** (the optional per-account scoping in §3.1 is deferred). Explicit rules always beat the learned map; the learned map beats the sentinel.

**Reasoning:** Category is mechanical and merchant-deterministic ("Whole Foods is always Groceries"), so it's safe to learn and re-apply. Entity isn't, so learning it would mis-attribute. Confidence-by-repetition keeps a single example tentative (review it) while letting a confirmed pattern go green, matching how the operator actually trusts the system more over time. Global keying is simpler and right for the common case; per-account scoping can be added later without breaking the key.

**Bulk-learning bug fixed:** `_learn_vendor_category` now flushes after each upsert so that bulk-applying one category across many same-merchant rows learns once (count = N) rather than attempting duplicate inserts (UNIQUE violation).

**Override is the one edit path, now also the teacher:** the "Why?" side panel's override and the grid's inline/bulk edits all go through `PATCH /api/transactions/{id}` / `/bulk`, which is what writes the learned map — so every correction teaches, from every surface.

**Immediate propagation (added same day, per trainer feedback):** confirming a category now **immediately re-applies the cascade to the other non-manual rows with the same merchant** (`_propagate_learning`, targeted by `lower(merchant)` so it stays cheap), so an already-imported statement updates in place — no re-import, no manual "Re-run rules". The confirmed row stays the authoritative manual one (green category); the others become the learned category (yellow until repetition makes them green). Cost-center is still **not** auto-learned/propagated (who/which-building isn't merchant-deterministic); for "this merchant is always this cost center", make a rule (which already auto-applies on save).

**Non-disruptive inline edits + card default pulled forward (trainer feedback, same day):** (1) The full grid reload after an inline edit was disruptive — setting a category yanked the row before the operator could add the cost center. Fixed: `PATCH /api/transactions/{id}` returns `{transaction, also_updated}` and the grid patches just those rows **in place** (no reload), so the edited row stays put and editable while same-merchant rows still update. (2) The **card-default entity layer** (§3.2 layer 4) was pulled forward from slice 1A.8 — it's independent of the location parsing that slice is really about. The card's `default_cost_center_id` now fills the entity axis when no rule does (source `card_default`, **yellow** — a soft prior, never overriding a rule/manual edit, always reviewable). Applied at ingest; changing a card's default re-applies the cascade to that card's existing rows (`recategorize_account`).

---

## 2026-06-09 — New slice 1A.6 inserted (account & import management + coverage timeline); later slices bumped +1

**Decision:** A new **Slice 1A.6 — Account & import management + coverage timeline** is inserted before the learned vendor map, bumping the rest of Phase 1A by one: learned vendor map → 1A.7, geography → 1A.8, Claude API → 1A.9, flag dock → 1A.10, per-entity dashboards → 1A.11. Scope: per-source-file **delete** (cascade — its transactions + audit events, freeing dedupe slots), a **coverage endpoint** (merged spans + gaps per card), and an **Accounts-tab UI** showing each card's imports (with delete) and a **coverage timeline with visible gaps**. **No re-assign-to-another-account** (the trainer confirmed delete + re-import is sufficient, avoiding dedupe-key recomputation). No new tables — `source_files` already holds everything.

**Reasoning:** The trainer is actively loading real statements now, so delete/re-import hygiene and coverage-gap visibility are immediately useful *during* import, before mis-imports accumulate. It's a small, self-contained extension of the 1A.3 ingestion/accounts theme, so it doesn't sap momentum. It also pays forward into Phase 2: the coverage spans/gaps are exactly the data reconciliation needs to gate a reconcile window, so the work is reused, not throwaway. The cost — delaying the learned vendor map by one slice — is acceptable and arguably beneficial: the learned map seeds from confirmed transactions, so cleaner/more-complete imported data first gives it more to learn from.

**Overlap + delete interaction (documented so it isn't surprising):** dedupe attributes a shared row to whichever file imported it *first*. So if files A and B overlap and A is deleted, the overlap rows (owned by A) are removed even though B also covered that range; re-importing B restores them (dedupe slots are freed). The coverage timeline reads from uploaded-file spans, so it still shows B covering that range. The delete confirmation surfaces this.

---

## 2026-06-09 — A rule may set just one axis (category or cost center), not both

**Decision:** `categorization_objects.category_id` and `cost_center_id` are now **nullable** (migration 0005); a rule must set **at least one** (enforced in the API, both on create and patch). The categorizer resolves the two axes **independently**: among matching rules, the best one that *sets a category* fills the category axis, and the best one that *sets a cost center* fills the entity axis — they can be different rules, and an axis no rule fills falls through to its sentinel. This makes the two-cascade design (§3.1 / §3.2) literal rather than "one matched rule fills both."

**Reasoning:** The trainer wants to express "tag this as Utilities but let me decide whose cost center it is" — a category-only rule. Forcing every rule to assign both axes overtags: it would auto-assign a cost center the operator didn't actually want, defeating the red→yellow→green triage. With a category-only rule, such a charge reads category-green / entity-yellow ("assign the cost center"), which is exactly the desired to-do state. The form marks the always-required fields (name, vendor pattern) with red asterisks and lets either axis be “none”.

---

## 2026-06-08 — Slice 1A.5: rules table scope, geography deferral, and re-categorize semantics

**Decision:**
- **`categorization_objects` holds two kinds this slice** — `recurring_expectation` and `one_off_rule` — via the `kind` discriminator. They share a match grammar (vendor pattern + optional amount range + optional account constraint) and both carry a category *and* a cost center. This is a partial realization of §9A's "unified" table.
- **Geography rules stay in their existing dedicated `geography_rules` table** (built in migration 0001) and are **deferred to slice 1A.7**, where the location parser they depend on is built. The "Create rule" picker shows all three cards (§5.2) but the Location-based card is **disabled** for now. The flat view will UNION geography rows in once 1A.7 lands. (This is a deliberate, smaller deviation from §9A's single-table phrasing — geography's match shape is genuinely different and merging tables before its cascade exists would be churn.)
- **Amount ranges are stored as a positive magnitude** and matched against `abs(amount_cents)` — the operator means "between $50 and $300," not signed cents.
- **"Re-run rules" re-categorizes per axis, preserving manual edits.** A transaction axis whose source is `manual_user` is never overwritten; the other axis is still re-evaluated. So a row you hand-categorized keeps its category while the cost-center axis can still pick up a rule.
- **Precedence (§3.5) implemented:** recurring beats one-off; within a kind, narrowest amount range wins, then account-specific beats "any", then higher priority; a genuine tie still applies the match but downgrades the flag to **yellow** and logs a `rule_conflict` event. A recurring match on an unexpected card is yellow on the entity axis.
- The categorizer now runs **at ingest** (fresh rows auto-tag, falling back to the sentinels), replacing the sentinel-only tagging from slice 1A.3.

**Reasoning:** The two rule kinds in this slice share a shape and a cascade (layers 1–2), so one table + one engine is clean and testable in a session. Geography is a different shape on a different slice; deferring it (card visible-but-disabled) keeps the UI honest about the roadmap without building dead code. Per-axis manual preservation matches the house-rules promise that user corrections are authoritative and never silently lost. Magnitude-based amount matching keeps the rule UI in the operator's mental model (dollars), not the internal sign convention.

**Note for the trainer's broader concern (auto-generating rules from history):** hand-written rules here cover only structural cases. Bulk inference from past categorization comes later — the learned vendor map (slice 1A.6, learns from confirmations) and the historical Excel import (slice 1B.1, bulk-seeds the learned map + canonical categories from thousands of historical rows).

---

## 2026-06-08 — Sentinel flag colours by kind: Unassigned-Personal/Business are yellow (to-do), not red (refines §3.4)

**Decision:** Sentinels no longer all flag red. Each carries a fixed colour reflecting *how unresolved* it is (`app/models.py` → `SENTINEL_FLAG_COLOR`):
- **red** — a decision is missing: `Uncategorized` (no category) or `Needs-Review` (don't even know personal vs business).
- **yellow** — a to-do: `Unassigned-Personal` ("personal, but who?") and `Unassigned-Business` ("business, but which building?").

This applies wherever a sentinel lands — at ingest and on a manual edit. The earlier rule "any sentinel is red" (§3.4) and the prior same-session fix "manual edit to a sentinel → red" are **superseded**. A manual edit to a *real* category/cost-center is still green.

The practical effect is a natural red → yellow → green progression for the operator: a fresh import reads **red** (Uncategorized dominates); assigning a category drops it to **yellow** ("now assign the person/building"); assigning a real entity makes it **green**. Fresh imports keep `Unassigned-Personal` as the default cost-center sentinel (so they surface as the yellow to-do once categorized); `flag_color_effective = max(category_flag, entity_flag)` keeps them red until then.

**Reasoning:** The trainer pointed out that yellow is the right signal for "to-do / known-but-incomplete / inferred-and-worth-a-glance," while red should mean "needs a real decision." Collapsing all sentinels to red lost that distinction and made the review queue undifferentiated. Yellow-for-partial matches how the operator actually triages, and aligns with the existing rule that location/card-default inferences are at most yellow.

**Also this session (smaller hardening, same date):** unhandled API errors now append a full traceback to `<data_dir>/error.log` and return the error type to the client (a bare 500 is useless to a non-technical operator); and `DatabaseLocked` returns a clean **423 "please unlock"** instead of a 500 (it can occur mid-session on a dev `--reload` restart). The grid also gained: flag-dock counts that are clickable filters with hover tooltips explaining each colour, per-account tabs (plus an "All accounts" master view), and a date-range filter (from/to + Last-30-days / This-month / This-year presets). `flag-counts` accepts `account_id`/`date_from`/`date_to` so the dock matches the filtered view.

---

## 2026-06-08 — Grid MVP (1A.4): client-side row model + Community cell editor; one manual-override backend path

**Decision:** The transactions grid ships on **AG Grid Community v35** using the **Theming API** (dark quartz, no legacy CSS imports; modules registered once in `main.tsx`). For the MVP:
- **Client-side row model**, loading up to 1000 rows per view. The backend list endpoint (`GET /api/transactions`) already paginates (`limit`/`offset`/`total`) and filters server-side, so swapping in AG Grid's infinite/server-side row model later is additive, not a rewrite. The server-side requirement for >5k rows (§4.9) is deferred until real volume warrants it.
- The inline Category/Cost-center editor is the Community **`agSelectCellEditor`** (a plain dropdown). The architecture's "search-as-you-type" (§4.3) is `agRichSelectCellEditor`, which is Enterprise-only; we are not taking an Enterprise license, so search-as-you-type is deferred (the dropdown is keyboard-navigable and adequate at current category/cost-center counts).
- **Every edit — inline cell, bulk toolbar, and the future side panel (1A.6) — goes through one backend path**: `PATCH /api/transactions/{id}` and `POST /api/transactions/bulk`. That path stamps the edited axis `manual_user` / confidence 1.0 / green, clears its rule ref, and writes a `transaction_events` audit row. Centralizing it keeps the audit trail and flag semantics identical regardless of which UI surface made the edit, and gives 1A.6's learned-vendor-map write-back a single hook.

**Reasoning:** Community covers every behavior the daily loop needs (inline edit, multi-select, filters, sorting) at zero license cost — the architecture already chose Community (2026-06-04). Client-side rendering is simpler to build and debug for the MVP while the dataset is small, and the paginating endpoint preserves the upgrade path. Forcing all edits through the override endpoint is the same discipline the house rules require for traceability ("every categorized transaction must record what produced its tag").

---

## 2026-06-05 — Dedupe key gains a discriminator so legitimate duplicate charges import (refines architecture §2)

**Decision:** The transaction dedupe key becomes `SHA-1(account_id, posted_date, amount_cents, description_normalized, discriminator)`, where `discriminator` is:
- the bank's **per-transaction reference number** when the CSV has one (the column mapping gains an optional `reference` field; BofA's "Reference Number" is auto-suggested), else
- the row's **occurrence index among identical rows within the same file** (`#0`, `#1`, …).

This **supersedes** the original §2 edge-case behavior ("two genuinely identical same-day same-amount charges from one merchant … the second one is treated as a duplicate").

**Reasoning:** The trainer flagged a real failure mode: routine repeat charges — two equal subway fares from the same vendor on the same day — were silently skipped as duplicates. The bank's reference number is the authoritative way to tell "this is the same posted transaction I already imported" from "this is a second, distinct charge that happens to look identical." When a bank provides no reference, the in-file occurrence index preserves both invariants that matter: N identical rows in one statement import as N charges, and re-importing that same statement still produces the same N keys and dedupes. `Force-import as new` is retained for the rare case of forcing a copy beyond what the file contains.

**Compatibility note:** Because the key formula changed, transactions imported under the *old* formula won't dedupe against a re-import under the new one (the hashes differ). This only matters for data imported during 1A.3 development before this change; a `make reset-dev-db` (or just not re-importing those specific files) avoids spurious duplicates. No production data exists yet.

---

## 2026-06-05 — Drag-and-drop reordering and cascade-delete are shared primitives across all list panels

**Decision:** Drag-and-drop reorder and the delete/cascade-delete confirm are factored into reusable frontend primitives (`frontend/src/components/common/SortableList.tsx` — `SortableList` / `SortableRow` / `DragHandle`; and `confirmDelete.ts` — `confirmCascadeDelete`). Every list panel uses them: `CategoriesPanel` was refactored onto them and `AccountsPanel` adopts them, and future list panels (rules, cost centers, etc.) are expected to as well. On the backend, each reorderable resource exposes a `PUT …/reorder` endpoint taking an ordered id list and a `sort_order` column (added to `accounts` in migration 0003, matching `categories`).

**Reasoning:** The trainer asked that reorder and delete behave the same everywhere and not be re-implemented per panel. Centralizing the dnd-kit wiring (sensors, keyboard accessibility, the drag handle) and the cascade-confirm copy keeps the interaction identical across panels, removes duplicated code, and makes the next list panel cheap to build correctly.

---

## 2026-06-05 — First ingestion adapter is Bank of America (resolves Open Question #2)

**Decision:** The first bank ingestion adapter is **Bank of America**, not Chase. This resolves architecture §14 Open Question #2, which had recommended Chase. The trainer chose BofA because that's the statement data they have on hand to validate against. More banks follow in later slices; the adapter abstraction (`app/ingest/adapters/`) makes adding one a single file plus its sign-convention test.

**BofA credit-card specifics encoded in the adapter:**
- Header layout `Posted Date, Reference Number, Payee, Address, Amount`; only a posted date is provided, so both date fields map to it.
- **Sign convention is identity** — BofA credit-card exports already store charges as negative and payments/credits as positive, which matches our internal convention, so `flip_sign = False`. The sign-convention unit test (`backend/tests/test_bofa_adapter.py`) pins "charges negative, credits positive." If a real statement ever arrives with charges positive, flipping is a one-line change in `bofa.py` plus a test update.
- The suggested column mapping maps `description` to **both** `Payee` and `Address` (joined), so the city/state in `Address` is preserved inside `description_raw` for the location parser in slice 1A.7 — without modeling location yet.

**Reasoning:** Building the adapter the trainer can actually exercise on real data this week is more valuable than matching the doc's default. The choice is cheap to revisit — Chase becomes just another registered adapter later.

---

## 2026-06-05 — Ingestion uses the Python stdlib `csv` module and a JSON upload payload (not pandas / multipart)

**Decision:** Slice 1A.3's CSV ingestion parses with the standard-library `csv` module, and the browser uploads the file as a JSON string field (the frontend reads the file as text) rather than as a `multipart/form-data` file.

**Reasoning:**
- **stdlib `csv` over pandas.** The house-rules stack lists "pandas for data work," but the ingestion path only needs row-wise parsing, sign normalization, and dedupe-hashing — all of which the stdlib does cleanly and explicitly, with no added dependency in the PyInstaller sidecar that Phase 1B has to bundle (bundle size matters there). pandas remains the right tool when genuinely heavy/columnar data work appears (e.g. the historical-Excel wizard, slice 1B.1); this is not that.
- **JSON upload over multipart.** Statement files are small, the app is single-user and local, and the frontend already needs to hold the file text in memory to support "Force-import as new" (which re-submits the same content with a `force_keys` list). Sending the content as a JSON string avoids adding `python-multipart` to the backend and keeps the force-import re-submit trivial. If large-file uploads ever matter, switching to multipart is a localized change in `ingest_api.py` and the frontend `api.ts`.

These are revisitable implementation choices, recorded so a future slice that reaches for pandas or multipart does so deliberately rather than by surprise.

---

## 2026-06-04 — Category lifecycle: cascade-delete + bulk-reassign as first-class affordances

**Decision:** The Categories panel exposes three distinct ways to remove or relocate transactions tagged with a category:

1. **Deactivate.** Reversible. Row stays in the DB and on every transaction tagged with it; only the inline-edit dropdown filters it out. Used when the category isn't in active use but its history should still display under that name.
2. **Bulk reassign** (`POST /api/categories/{from}/reassign-to/{to}`). Available on every row that has transactions, **including the sentinel `Uncategorized`**. Moves all tagged transactions from one category to another in one atomic update. This is the "press a button to recategorize every blank cell at once" affordance.
3. **Delete.** By default, blocked if any transaction still references the category (returns 409 with the count). Pass `?cascade=true` (exposed in the panel's confirm dialog) to also delete the tagged transactions. Sentinels are never deletable, cascade or not.

Every category in the list response now carries a `transaction_count` so the panel can show "N tagged" inline and decide which affordances to expose per row.

**Reasoning:** The original design required the operator to reassign-then-delete in two manual steps, which is friction without much safety benefit (the cascade is destructive but recoverable — deleted transactions can be re-imported from CSV because the dedupe slot is freed). Exposing cascade behind an explicit confirm gives the operator a one-button "I want this gone" path while still preserving the default "safe" behavior. Bulk reassign generalizes the "empty Uncategorized into a real category" use case: the same mechanic also handles "I'm killing this category, move its history into Other" and "I just deactivated X, consolidate its old transactions into Y."

The sentinel `Uncategorized` participates in bulk reassign (as a source) but never in deactivate, rename, delete, reorder, or be-a-reassign-target (it's always active; reassigning *into* the sentinel would be a manual downgrade and isn't supported).

---

## 2026-06-04 — Multi-project capability acknowledged as a future direction; forward-compat constraints documented; no code change now

**Decision:** Multiple isolated workspaces in one install ("projects") is a planned future capability for use cases like reconciling for multiple unrelated families, taking financial-close snapshots, and sandboxed experimentation. It is **not** scoped into Phase 1A, 1B, or Phase 2. A new architecture §13.8 documents the intended file-system layout (`projects/<name>/{db.sqlite,secrets.enc,source_files/}`), the forward-compatibility constraints on current code (chiefly: code that wants the DB path must call `settings.db_path` and never hardcode a fixed location), and the open design questions that are deliberately deferred (copy-from-existing UX, per-install vs per-project API key, archive semantics). No refactor is performed now; the current single-project codebase already satisfies the forward-compat constraints because `app/config.py` derives paths from `data_dir` and `app/db.py`'s lock/unlock primitives map cleanly to "switch project."

**Reasoning:** A new calendar year of reconciliation does not by itself require multi-project — `reconciliation_start_date`, date-windowed dashboards (§5.4), and Phase 2's per-window reconciliation runs already handle the rolling-data case within a single DB. Multi-project is only needed when the *dimensional* data differs (different family, different cards) or when the operator wants a sealed snapshot. Building it now would require designing the copy-from-existing UX before we know which data is worth carrying across projects, and would add operational surface (project picker, switching, archiving) before there's a real second project to test against. Documenting it as a future capability with cheap forward-compat constraints lets us add it cleanly later if it becomes the right answer — or stay single-project indefinitely if it doesn't.

---

## 2026-06-04 — Recurring-expectation "expected card" mismatch is yellow-flag-not-block (decided)

**Decision:** When a recurring expectation matches a transaction but the transaction landed on a different card than the expectation's `expected_card`, the match still fires and the entity-axis flag is upgraded to yellow with the explanation "matched recurring expectation on unexpected card." This is no longer an open question.

**Reasoning:** Cards rotate (lost card replaced, new credit card opened, family member switches their default), and the operator paying with a different card this month is a normal occurrence — not a signal that the rule is wrong. Blocking the match (red flag) would generate noise; matching silently (green) would hide a real signal worth a glance. Yellow tells the operator "this matched, but worth a look in case you want to update the expected card."

---

## 2026-06-04 — Phase 1B slice 1B.1 (historical Excel import) scope-slim: no Costco/Amazon item linking, no `transaction_annotations`

**Decision:** Slice 1B.1 implements only: per-sheet historical transaction ingest, canonical-category derivation (proposing additions to the starter list), learned vendor map seed-rule generation, and the slimmed `seed.db` export. Costco/Amazon item-list linking and the `transaction_annotations` table are out of scope for Phase 1 entirely (both 1A and 1B). Item-level review re-enters scope no earlier than after Phase 2, when transaction splits become a first-class concept.

**Reasoning:** §14 open-question #5 already acknowledged item-level handling was likely to be deferred. Building annotation infrastructure for a feature that may end up subsumed by a real splits model is wasted work. Keeping 1B.1 focused on the three artefacts that actually shape the shippable seed (categories, learned map, transactions) makes the slice testable in roughly a session and avoids coupling the seed-production step to splits-design decisions that haven't been made.

---

## 2026-06-04 — Phase 1 split into Phase 1A (working app on Mac) and Phase 1B (distribution to Windows)

**Decision:** The previously single Phase 1 splits into two sub-phases. Phase 1A is slices 1A.1–1A.10 (formerly 1.1–1.10): full working categorization + grid + rules + learned map + geography + Claude API + dashboards on Mac, used by the trainer on real CSV data for several weeks. Phase 1B is slices 1B.1–1B.3 (formerly 1.11–1.13): historical Excel import, Tauri + sidecar + Windows MSI, smoke tests, handoff dry-run. Phase 1B does not begin until Phase 1A's categorization correctness has been validated on real data over multiple weeks of trainer use.

**Reasoning:** The original 13-slice Phase 1 bundled the working app with full Windows distribution. Distribution is a different kind of risk (packaging, cross-platform, installer signing) than categorization correctness, and introducing it before the categorizer's behavior is trusted would interleave the two concerns. Validating Phase 1A on real data first means the seed DB shipped in Phase 1B carries trained categorization the trainer already trusts.

---

## 2026-06-04 — Claude API payload expanded beyond merchant/amount/date; field list enumerated in house rules

**Decision:** The house rule on outbound API payload, which previously said "scrub to merchant text, amount, and date only," is updated to explicitly enumerate the permitted fields: merchant, scrubbed description, amount_cents, transaction_date, currency, location_city, location_state, recent confirmed `(merchant → category)` few-shot pairs, the candidate canonical category list, and (on the entity-cascade call only) the resolved category plus anonymized cost-center kinds (`personal`/`business` with anonymized slugs like `Building-1`). Personal cost-center identity (which family member) is **never** sent.

**Reasoning:** The original house rule was written before the architecture had a category cascade and a learned vendor map. As the cascade design crystallized, several useful signals (the canonical category list, few-shot examples) became natural to include in the API call without expanding what's actually sensitive. The expansion needs to be in the house rules — not just the architecture doc — so that future feature work that wants to add a new field to the payload bumps into an explicit rule rather than silently growing the wire format.

---

## 2026-06-04 — Soft card defaults: every transaction goes through full inference; card default is a prior, not an override

**Decision:** A card's `default_cost_center_id` participates in the entity cascade as a low-confidence (0.6, yellow) fallback layer (entity cascade layer 4). It does not short-circuit earlier layers. If any earlier layer (recurring expectation, one-off rule, geography rule) fires, that wins. Transactions whose final cost center came from `card_default` carry `entity_source = 'card_default'` and a yellow `entity_flag`, prompting the operator to confirm.

**Reasoning:** Cards are shared in practice — even cards nominally assigned to one person see significant overlap. A hard override would silently misattribute the deviation cases. Treating the card's default as a prior keeps the affordance ("most charges on this card are Curtis's") while forcing every transaction through inference, so the geography rule and the recurring expectation still get their say. Yellow-flagging the card-default cases makes the silent-misattribution failure mode visible.

---

## 2026-06-04 — Two-sub-flag model: `category_flag` and `entity_flag` stored independently

**Decision:** Each transaction carries two flag columns — `category_flag` and `entity_flag` — each independently green/yellow/red. The displayed colour is `max(category_flag, entity_flag)`. The per-transaction "why?" view shows them separately so the operator can see exactly which axis is shaky.

**Reasoning:** A single combined flag would hide which axis is uncertain. A transaction with a confidently-resolved category but a location-inferred entity, and a transaction with an uncertain category but a confidently-attributed entity, both display as yellow at the row level — but the operator's review action is completely different in the two cases. Storing the axes independently lets the side panel be precise about which axis to focus on, while a single combined display colour keeps the grid scannable.

---

## 2026-06-04 — Sentinel cost centers are real, populated values, not NULLs

**Decision:** The database schema enforces `NOT NULL` on `transactions.cost_center_id` (and `transactions.category_id`). When the categorizer cannot make a confident pick, the row is tagged with a sentinel cost center (`Unassigned-Personal`, `Unassigned-Business`, or `Needs-Review`) or category (`Uncategorized`) and paired with a red flag. Sentinels are real rows in `cost_centers` / `categories` with reserved slugs that the UI prevents from being deleted or renamed.

**Reasoning:** The house rules require "no untagged state." But the categorizer cannot always make a confident pick at ingest time, and blocking ingest on every ambiguous row would make CSV imports painful. Using sentinel values rather than NULLs lets the schema stay strict (no `NULL` cost center anywhere downstream), the UI stay coherent (every row has a cost center to display), and uncertain rows surface clearly via the red flag and the sentinel's name — the operator sees "Unassigned-Personal" in the cell rather than an empty cell or a NULL.

---

## 2026-06-04 — Two-track dev workflow: `build/seed.db` as deterministic build input

**Decision:** The MSI build (Track A) reads `build/seed.db` as a pre-existing binary asset. Running the Historical Excel wizard and producing a fresh `seed.db` (Track B) is a separate, infrequent step. `make installer` never invokes the wizard; if `build/seed.db` is missing, the build fails fast with a message pointing at Track B. A dev-only "Reset to seed" Settings action lets the trainer rehearse the operator's first-launch flow locally without spinning up a Windows VM.

**Reasoning:** The trainer iterates on app code far more often than on training data. Coupling every code rebuild to a wizard walk would be painful and would also tempt accidental seed regeneration. Treating `build/seed.db` as a versioned build asset (gitignored, produced by Track B, consumed by Track A) makes the daily dev loop fast and the training step explicit.

---

## 2026-06-04 — Distribution: Tauri shell + Python sidecar + Windows MSI installer with first-launch passphrase rotation

**Decision:** Ship as a Tauri-shelled desktop app on Windows. The React frontend is bundled as static files inside the Tauri binary; the FastAPI/Python backend runs as a PyInstaller-built sidecar process on a random localhost port. The MSI installer bundles `seed.db` (encrypted under a known dev passphrase). On first launch, the app detects no existing `%APPDATA%\FamilyOfficeRecon\db.sqlite`, copies `seed.db` into place, prompts the operator for their own passphrase, and atomically re-encrypts the DB via `PRAGMA rekey` — at which point the dev passphrase becomes useless. The operator's Anthropic API key is pre-populated in `seed.db` by the trainer before sealing.

**Reasoning:** Tauri keeps the bundle small (10–20 MB vs Electron's 100+) without sacrificing the React + Python stack already settled. The baked-in-seed plus first-launch rotation gives a one-step handoff: the operator double-clicks an MSI, sets a passphrase, and is immediately productive on trained data. Pre-populating the API key spares the operator from ever dealing with Anthropic.

---

## 2026-06-04 — Two distinct users in the lifecycle: trainer (Mac) vs operator (Windows)

**Decision:** The system is designed around two users with different surfaces. The trainer (Curtis) develops the app on Mac, trains it on historical Excel data via a dev-only wizard, and ships a preconfigured Windows MSI to a non-technical primary operator who runs it day to day. The shipped operator experience does **not** include the historical Excel wizard. Updates after handoff arrive via new MSIs whose bundled `seed_rules_pack.json` can be applied non-destructively (operator's data always wins on conflict).

**Reasoning:** Conflating the trainer's tooling with the operator's daily UI would either bloat the shipped app with dev-only surfaces or force the operator through configuration they can't reason about. Separating them lets the daily UI be optimised purely for the upload-CSV → fix-flagged-cells loop, while the trainer keeps the heavyweight one-time tooling locally.

---

## 2026-06-04 — Primary daily workspace is an Excel-like AG Grid, not a list view or dashboard

**Decision:** The transactions grid built on AG Grid Community is the centerpiece of the shipped app. Inline-editable Category and Cost-center cells, multi-row selection with bulk apply, optional "save as rule" write-back from a bulk apply (auto-detects the common pattern), per-column filters with a default "yellow & red only" view, group-by any column, virtualized rows. The per-transaction "why?" view becomes a slide-out side panel rather than a separate page. The flag dock click-throughs filter the grid rather than navigate away. Dashboards and the Rules UI are secondary surfaces reached deliberately.

**Reasoning:** The daily operator is Excel-fluent and will spend the majority of their time in the data. A grid-first design matches that intuition, makes bulk corrections cheap, and keeps the "fix N similar rows" workflow a single action rather than N. The plan's other surfaces become callable affordances around the grid instead of competing with it.

---

## 2026-06-04 — Category cascade runs before entity cascade; geography is a first-class third rule kind

**Decision:** The categorizer runs two sequential cascades — first category, then entity. The entity cascade can read the just-resolved category, enabling rules like `(location: NYC, category: Travel) → Joint`. Geography rules become a first-class rule kind in their own table (`geography_rules`), alongside one-off rules and recurring expectations, editable in the same Rules UI. Geography rules are flagged at most yellow regardless of confidence — geography is always reviewable.

**Reasoning:** Operationally, "NYC groceries are Curtis but NYC travel is the parents visiting" is a category-conditioned attribution and can't be expressed by a location-only heuristic. Splitting the cascade into two phases lets the simple case (location-only default) and the override case (location + category) coexist by a single most-specific-wins priority.

---

## 2026-06-02 — Phase 1 scope: credit-card side only, with per-entity running totals

**Decision:** Phase 1 ingests credit-card CSVs, categorizes and entity-tags them, and shows per-entity views with running negative totals (charges only, no reimbursements). Phase 2 introduces the central account, deposit parsing (entity name from description), and the reconciliation engine. Phase 3 adds Teller for automated ingestion.

**Reasoning:** The user wants visibility into "what does each building cost us in business charges, accumulating" before tackling the more complex matching logic. This also gives the categorization and entity-tagging discipline several weeks of real use before reconciliation depends on it.

---

## 2026-06-02 — Reconciliation is period-based, per entity, not per charge

**Decision:** Reconciliation sums business charges per entity per window and compares against reimbursements tagged to that entity in the same window. It does not attempt to match individual charges to individual deposits.

**Reasoning:** Reimbursement deposits from the management company carry only the entity name in the description, not a breakdown of which specific charges they cover. Per-charge matching is therefore not generally possible. Period-based balance verification per entity is what the user actually cares about ("did the entity reconcile to zero"). For lump-sum-reimbursed entities, outstanding balances carry forward across windows until settled.

---

## 2026-06-02 — Reconciliation runs as an explicit windowed action with CSV coverage gating

**Decision:** Reconciliation is not a background process. The user picks a date window; the system verifies that every relevant CSV (all credit cards plus the central account) covers the window through end-date + lag buffer; only then does the reconcile action activate. If coverage is incomplete, the system identifies exactly what's missing.

**Reasoning:** Reconciling on incomplete data produces misleading "missing reimbursement" alarms. Forcing completeness before reconciliation makes the report trustworthy.

---

## 2026-06-02 — Sign convention: money-out negative, money-in positive

**Decision:** The normalized transaction schema stores all money-out (charges, debits) as negative amounts and all money-in (deposits, reimbursements, refunds) as positive. CSV normalization translates each source's convention into this internal one.

**Reasoning:** One consistent convention makes running tallies natural (sum across all transactions for an entity → zero means reconciled, negative means owed money) and removes per-bank quirks from downstream logic.

---

## 2026-06-02 — Three-axis tagging on every transaction

**Decision:** Every transaction is tagged with a category, a personal-vs-business flag, and a cost center. Cost center is always populated — either a family member / Joint (personal) or a building entity (business). No untagged state.

**Reasoning:** The user's actual operational need is split-by-person on the personal side and split-by-building on the business side. A required cost-center tag enforces that discipline at ingest time rather than as an afterthought.

---

## 2026-06-02 — Cost centers are tags, not financial actors (supersedes earlier model)

**Decision:** Cost centers (buildings, family members, Joint) are tag dimensions on transactions. They do not own accounts. All credit cards are personal. The only non-card account is the single central account that receives reimbursements from the management company.

**Reasoning:** The user clarified that the financial reality is "Mom and Dad pay for everything." Buildings don't have their own cards or bank accounts in this system. The point of entity tagging is visibility and reimbursement verification, not modeling inter-entity money flow. This simplifies the data model substantially.

**Supersedes:** the earlier model where buildings were treated as cost centers with their own associated accounts and per-entity reimbursement flows.

---

## 2026-06-02 — Yellow/red flagging with a persistent flag dock

**Decision:** Flags are green (none), yellow (category uncertain or entity inferred via location/heuristic, running tally still on track), or red (entity uncertain, missing recurring charge, or significant tally imbalance). A persistent flag dock at the top of the workspace shows current flags; clicking a flag navigates to the underlying item.

**Reasoning:** The user explicitly prioritized reimbursement-verification over exact categorization for business charges, so the flag system needs to express that priority. The flag dock makes the system's open questions impossible to ignore without being intrusive.

---

## 2026-06-02 — Recurring expectations are unified objects (rule + expectation + dashboard config)

**Decision:** A single object per cost-center-card-vendor combination encodes (a) the rule for auto-categorizing matching charges, (b) the expectation of when a matching charge should appear, and (c) the dashboard's understanding of "what this entity normally pays." One-off (non-recurring) rules exist as a simpler sibling concept.

**Reasoning:** The user described these as one concept: "entity 1 has a recurring bill on card B, where money should be reimbursed into account X." Splitting it into separate objects would create synchronization burden and is conceptually unnecessary.

---

## 2026-06-02 — Location-based inference allowed with yellow flagging

**Decision:** The categorizer may infer cost-center attribution from merchant location (parsed from transaction descriptions) given the family's known geography (parents CA, kids NY/NC). Any location-inferred attribution is yellow-flagged for review.

**Reasoning:** A useful signal that catches a meaningful fraction of ambiguous cases (a Manhattan charge on a shared card is likely Kid 1). Yellow flagging prevents silent misattribution.

---

## 2026-06-02 — Historical Excel data imported in Phase 1 setup

**Decision:** Phase 1 includes a setup step where the user's consolidated historical Excel files are imported to derive (a) the initial canonical category list, (b) seed categorization rules, and (c) historical baselines for dashboards and trend views. The user reviews and approves the canonical list before it goes live.

**Reasoning:** Thousands of historical transactions are too valuable to leave unused — they're both training signal and trend data. Doing the import as a Phase 1 setup step (rather than later) means dashboards have meaningful content from day one.

---

## 2026-06-02 — Single central account for reimbursements

**Decision:** All reimbursements from the management company arrive in one central account. The system needs to handle exactly one such account.

**Reasoning:** Matches operational reality. Multi-account complexity is unnecessary.

---

## 2026-05 — Manual CSV upload for Phase 1 and 2; Teller as Phase 3

**Decision:** Phase 1 and 2 use manual CSV upload only, with strong UX (drag-and-drop, per-account remembered column mappings, duplicate detection, gap detection). Phase 3 adds Teller as an additional automated source for major US banks (BofA, Chase, Citi, etc.). The ingestion layer is architected as a clean abstraction so Teller slots in without touching downstream code.

**Reasoning:** Get a working system on real data first. Adopt Teller once the data model and rules engine are proven. Free tier (100 connections) is sufficient for family use. Browser automation explicitly ruled out for security and reliability reasons.

> **Partly superseded 2026-10-05** (Phase 3 plan audit): Teller is still primary, but SimpleFIN Bridge is the documented fallback, Plaid is rejected, the "100 free connections" claim is to be re-verified at Phase 3 kickoff, and Phase 3 starts only after the 1B handoff.

---

## 2026-05 — No browser automation against bank websites

**Decision:** Do not build credential-storing browser automation under any circumstances. Use Teller (Phase 3) for automated ingestion.

**Reasoning:** Violates bank TOS, requires storing bank credentials locally (worse security posture than aggregator), fragile to bank UI changes, triggers bank fraud detection.

---

## 2026-05 — Rules and categories are user-facing

**Decision:** All categorization rules, categories, thresholds, and context notes are managed in a dedicated UI by non-technical users. Nothing hardcoded.

**Reasoning:** The family needs to tune the system without code. Visible rules make categorization auditable. Prevents drift over time.

---

## 2026-05 — Canonical category list is enforced

**Decision:** The categorizer may only assign from a canonical list. New categories require explicit user approval in the UI.

**Reasoning:** Prevents semantic drift (e.g. "Vacation" vs "Travel" duplicates) that would corrupt the dashboard and reporting.

---

## 2026-05 — Categorization: lookup-table-first, Claude-API-fallback

**Decision:** Most transactions categorize via a learned lookup table of rules. Only novel/ambiguous transactions hit the Claude API. Human confirmations feed back into the lookup table.

**Reasoning:** Minimizes API cost, maximizes determinism, keeps most data on-device, gets cheaper and more deterministic over time.

---

## 2026-05 — Stack: FastAPI + SQLite/SQLCipher + React

**Decision:** FastAPI (Python) backend, SQLite encrypted with SQLCipher, React frontend, pandas for data work.

**Reasoning:** Python wins on data wrangling (pandas) which is the core of the app. SQLite avoids server setup for a local app. React handles dynamic dashboards well.

---

## 2026-05 — Local-first, single machine

**Decision:** App runs locally on one machine. No remote hosting, no multi-user auth.

**Reasoning:** Sensitive financial data. Local-first eliminates a large class of security risk. Family scale doesn't require hosting.