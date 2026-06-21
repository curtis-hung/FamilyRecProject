# Current Status

Updated at the end of every working session.

## Phase

Phase 1A — slices **1A.1–1A.10 committed** (1A.10 = `dad63ec`). 101/101 pytest green, `tsc` + `vite build` clean. The categorization cascade is complete (recurring → one-off → learned/geography → card default → Claude API → sentinel on both axes). **One Phase 1A slice remains: 1A.11 (per-entity dashboards).**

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

### Slice 1A.4 — The transactions grid (AG Grid MVP)
- **Backend `transactions_api.py`**:
  - `GET /api/transactions` — grid-ready rows (account/category/cost-center display fields joined server-side) with filters `flag` (review|red|yellow|green|all, default **review**), `account_id`, `category_id`, `cost_center_id`, `date_from/to`, `q` (text), and `limit`/`offset` pagination + `total`.
  - `GET /api/transactions/flag-counts` — red/yellow/green/total for the flag dock (effective = max of the two sub-flags, computed in Python so it works on the test schema too).
  - `PATCH /api/transactions/{id}` and `POST /api/transactions/bulk` — the **single manual-override path** for every edit: stamps the edited axis `manual_user` / confidence 1.0 / **green**, clears its ref, and writes a `transaction_events` row (`kind='manual_override'`, JSON from→to). The cascade is not re-run (user is authority, §3.4/§4.3).
- **Backend `GET /api/imports`** (in `ingest_api.py`) — past uploads (newest first) with each file's current imported-row count; powers the Import-history list. (The verbatim skipped-rows panel stays part of the 1A.3 upload result.)
- **Frontend grid** (`TransactionsGrid.tsx`, AG Grid Community v35, Theming API + dark quartz, modules registered in `main.tsx`): columns per §4.2 (flag pill, date, account, merchant, description, signed amount, **inline-editable Category + Cost-center** via `agSelectCellEditor`, Person/Business badge); per-column floating filters + a client-side quick-search; **flag dock** with live counts and view presets (server-side `flag`); **bulk-apply toolbar** (appears at ≥2 selected) → `/bulk`. Every inline/bulk edit calls the override path and refreshes counts. The grid is now the **Workspace** landing.
- **Import-history list** (`ImportHistory.tsx`) under the Import tab uploader, refreshed after each import.
- **Verified**: 18/18 pytest (added `test_transactions.py`: list filters, override-sets-green+event, both-axes→green leaves review, bulk, flag-counts), `tsc` clean, `vite build` clean, API e2e (list/patch/bulk/flag-counts/imports). **Not yet** clicked through in a browser — that's the trainer's DoD step.

### Slice 1A.4 follow-ups (2026-06-08, trainer feedback)
- **Flag colours reworked** (decision logged): `Unassigned-Personal`/`Unassigned-Business` → **yellow** (to-do), `Uncategorized`/`Needs-Review` → **red**. Applied at ingest and in the manual-override path via `models.SENTINEL_FLAG_COLOR`. Gives a red → yellow → green triage flow (fresh = red; categorized = yellow "assign who/which"; fully tagged = green). 19/19 pytest.
- **Flag dock**: red/yellow/green counts are now clickable filters with hover tooltips explaining each colour; `flag-counts` takes `account_id`/`date_from`/`date_to` so the dock matches the current view.
- **Account tabs** (All accounts + one per card) and a **date-range filter** (from/to inputs + Last-30-days / This-month / This-year presets) drive the server-side list + counts.
- **Error hardening**: unhandled errors append a full traceback to `<data_dir>/error.log` and return the error type; `DatabaseLocked` → clean **423 "please unlock"** (it can fire mid-session on a dev `--reload`). This explains the transient cost-center 500 seen during testing (a reload locked the DB between requests).

### Slice 1A.5 — Rules UI + cascade layers 1–2 (auto-categorization)
- **`categorization_objects` table** (migration 0004) holding `recurring_expectation` + `one_off_rule` kinds (shared vendor/amount/account match grammar; both carry a category + cost center). Geography stays in its own `geography_rules` table for slice 1A.8 (decision logged).
- **Categorizer engine** (`app/categorizer.py`): two-cascade matcher — recurring → one-off → sentinel. Vendor match (substring/regex/exact) + amount range (matched on `abs(amount_cents)`) + account constraint. §3.5 precedence: recurring beats one-off; narrowest range wins, then account-specific, then priority; a true tie → yellow + `rule_conflict` event. Recurring on an unexpected card → entity yellow.
- **Wired into ingest**: fresh rows auto-tag via the cascade, falling back to sentinels (replaces the 1A.3 sentinel-only tagging).
- **Rules CRUD API** (`/api/rules`): list (with per-rule `match_count`), create, patch, delete (detaches tagged transactions' refs). Validates non-sentinel category/cost-center, regex compiles, amount min ≤ max.
- **`POST /api/transactions/recategorize`**: re-runs the cascade over all transactions **per axis**, never overwriting a `manual_user` axis. Returns `{updated, total}`.
- **Frontend Rules tab** (`RulesPanel.tsx`): flat view (name/kind/category/cost-center/match/tagged-count/status + edit/delete), **"+ New rule" picker** (3 cards; Location-based disabled until 1A.8), and the kind-specific **Recurring** (adds schedule: frequency / day / tolerance / expected card) and **One-off** forms. **"Re-run rules"** button. Amount fields are dollars (converted to cents).
- **Rules can set just one axis** (refinement 2026-06-09, decision logged): `category_id` / `cost_center_id` are nullable (migration 0005); a rule must set **at least one**. The categorizer resolves the category and entity axes **independently** (a category-only rule + a cost-center-only rule can both fire on one row). The form marks required fields (name, pattern) with red asterisks and offers "— none —" on each axis. Editing a rule can clear an axis (proper PATCH semantics).
- **Verified**: 33/33 pytest (added single-axis + independent-resolution tests), `tsc` + `vite build` clean, and API e2e (create rule → import auto-tags PG&E green / Whole Foods red → add rule + recategorize → Whole Foods green; category-only rule → category green + cost-center yellow; no-axis rule rejected; manual edits preserved). **Not yet** clicked through in a browser.

### Slice 1A.6 — Account & import management + coverage timeline
- **`DELETE /api/imports/{id}`** — cascade-delete a source file's transactions (+ their audit events) and the source-file record; frees dedupe slots so a corrected file re-imports. Returns `{deleted_transactions}`.
- **`GET /api/imports/coverage`** — per credit-card account, **merged coverage spans + the gaps between them** (union of `source_files` spans; consecutive days are contiguous) plus a global min/max date for a shared axis.
- **Accounts tab** now shows, below the cards: a **coverage timeline** (`CoverageTimeline.tsx`) — one track per card on a shared date axis, covered ranges as green bars, **gaps as a hatched red break** (range labeled on hover) — and a per-card expandable **imports list** with a **Delete** button (confirm warns manual edits are lost + the overlap/re-import note).
- **Verified**: 38/38 pytest (added `test_imports.py`: span-merge/gaps, coverage endpoint, delete-cascade-frees-dedupe), `tsc` + `vite build` clean, and API e2e (two imports → one gap; delete one → its rows vanish + coverage updates). **Not yet** clicked through in a browser.

### Slice 1A.7 — Learned vendor map + "Why?" panel + bulk save-as-rule
- **`learned_vendor_map` table** (migration 0006) + **category-cascade layer 3** in `categorizer.py`: keyed on `merchant_normalized` (global; per-account scoping deferred). Confirming a transaction's *category* upserts it (`_learn_vendor_category` in `transactions_api.py`); the cost-center axis is **not** learned this way. Confidence climbs with repetition (`learned_confidence`): 1 confirmation = yellow, ≥3 = green. Rules still beat the learned map.
- **Learning wired into ingest + recategorize + manual/bulk override.** Fixed a UNIQUE-constraint bug: bulk-applying one category across many same-merchant rows now flushes after each upsert so the batch learns once (count = N) instead of inserting duplicates.
- **Immediate propagation**: confirming a category (inline cell edit, Why panel, or bulk) instantly re-applies the cascade to the OTHER non-manual same-merchant rows (`_propagate_learning`, targeted by `lower(merchant)`), so an already-imported statement updates in place — no re-import or manual "Re-run rules". The confirmed row stays manual/green; the others become the learned category (yellow). Cost-center is not auto-learned (use a rule for that).
- **Non-disruptive inline edits** (trainer feedback): `PATCH /api/transactions/{id}` now returns `{transaction, also_updated}`; the grid patches those rows **in place** (no full reload), so the row you just edited stays put and you can go straight to its cost-center cell. Shared `_recategorize_one` helper underpins recategorize + propagation + account-default re-apply.
- **Card-default entity layer pulled forward from 1A.8** (trainer feedback): the categorizer's entity cascade now applies a card's `default_cost_center_id` when no rule fills the entity axis (source `card_default`, **yellow** — a soft prior, never overriding a rule or manual edit). Applied at ingest, and changing a card's default re-applies the cascade to that card's existing rows (`recategorize_account` from `patch_account`). Geography (entity layer 3) + location parsing remain in 1A.8.
- **"Confirm as correct"** (`POST /api/transactions/{id}/confirm`, button in the Why panel): a yellow row whose tags are *inferred* (e.g. a learned category) stays yellow until confirmed — setting the other axis doesn't resolve it. Confirm stamps the current non-sentinel category/cost-center as manual_user/green (and teaches the learned map for the category), so an inferred row resolves in one click without re-typing the value. A sentinel axis can't be confirmed (must be set).
- **Learned map surfaced + editable in the Rules tab** (trainer feedback): `GET/PATCH/DELETE /api/learned-map` (`learned_map_api.py`). The Rules tab now has two sections — **"Your rules"** (the `categorization_objects`) and **"Learned from your confirmations"** (the vendor map): each learned entry shows merchant, an editable category dropdown, tentative/confident status, confirm count, and # currently tagged, with a **Forget** action. Re-pointing or forgetting an entry re-applies to that merchant's non-manual transactions immediately (reuses `_propagate_learning`).
- **`GET /api/transactions/{id}`** detail endpoint — full per-axis reasoning (source, ref name, confidence, explanation) + `transaction_events` history. Powers the panel.
- **"Why?" side panel** (`TransactionPanel.tsx`): opens from a new ⓘ column; shows both axes' reasoning, an **override** control (reuses the override path → also teaches the learned map), and history. Closes on Esc / ✕.
- **Bulk "Also save as a rule"** in the grid toolbar: computes the longest common merchant substring of the selection (greyed out if none ≥3 chars), and on apply creates a one-off rule (`contains "<pattern>"` → the applied category/cost-center, account-scoped if the selection shares one card).
- **Verified**: 43/43 pytest (learned-map match/confidence/relearn, learning-on-confirm, bulk-same-merchant-learns-once), `tsc` + `vite build` clean, API e2e (confirm → next import auto-tags via learned map; bulk → save-as-rule → next import green via rule). **Not yet** clicked through in a browser.

### Slice 1A.8 — Geography rules + location parsing (built, not yet committed)
- **Location parser** (`app/ingest/location.py`): `description_raw` → `(city, state)`, state normalized to a canonical 2-letter code (50 states + DC map lives here, nowhere else). Conservative heuristic — trailing-location only, all-caps city run capped at 3 words, **strips a known merchant prefix first** (so real BofA `"WHOLE FOODS MKT SAN FRANCISCO CA US"` → `"SAN FRANCISCO", "CA"`); over-captures rather than mis-attributes when unsure (a miss is safe). `test_location.py` (9 cases).
- **Location stored at ingest**: `service.py` parses + persists `location_city`/`location_state` on every new row (were always NULL before). `_recategorize_one` **back-fills** location on pre-1A.8 rows the first time it touches them (Re-run rules / card-default change / learned-map propagation) — so a geography rule applies to already-imported statements with no re-import.
- **Geography cascade layer 3** (`categorizer.py`): entity axis is now recurring → one-off → **geography** → card default → sentinel. `categorize()` gained an optional `geo_rules` arg (defaults to none → existing call sites/tests unaffected). Always at-most-yellow (location is reviewable). Most-specific wins; a category-conditioned rule (`NYC + Travel → Joint`) beats a location-only one and only fires once the category cascade resolved to that category.
- **Geography rules CRUD API** (`/api/geography-rules`, `geography_api.py`): list (with `match_count`), create, patch, delete (detaches tagged rows). Validates non-sentinel cost center / category, normalizes `match_state` on save (typo'd state → clean 400), requires city and/or state. Registered in `main.py`. Why-panel `_ref_name` resolves geography rule names; `TransactionOut` now carries `location_city`/`location_state`.
- **Setup wizard seeds geography rules** (`settings_api.py` + `SetupWizard.tsx`): per-person home location (city / state / accepted variants) → priority-1 rule; new **Overrides** step → priority-2 category-specific rules. Idempotent (skips an equivalent existing rule).
- **Rules UI** (`RulesPanel.tsx`): the **Location-based** card is enabled and opens a new geography form (city + variants textarea + state + optional category condition + priority); a **"Location rules"** section lists them with edit/delete. The Why panel shows the parsed 📍 location.
- **Verified**: 70/70 pytest (added `test_location.py` + `test_geography.py`: variant match, state guard, geography-beats-card-default, one-off-beats-geography, category-override, ingest DoD for BROOKLYN NY / NEW YORK NY → home person, backfill-on-recategorize, API normalize/validate/delete-detaches), `tsc` + `vite build` clean. **Not yet** clicked through in a browser — that's the trainer's DoD step.

### Slice 1A.9 — Claude API fallback (committed, `3ae44c7`)
- **Secrets store**: `secrets` table (migration 0007) + `Secret` model; the Anthropic key lives encrypted-at-rest in the DB (decision logged; refines the architecture's separate-file wording). Key value never returned by the API.
- **Scrubbing utility** (`app/scrub.py` + `test_scrub.py`): the single chokepoint enforcing the house-rules payload contract — strips card last4 masks, long digit runs, family-member names, and account identifiers; emits only the permitted fields. The entity payload never names a person (only `personal` + anonymized `Building-N`).
- **Claude classifier** (`app/claude_classify.py`): the last layer of both cascades. Network isolated behind a `Transport` (`AnthropicTransport` = real `messages.parse` with a Pydantic schema + cached system prompt; tests inject a `FakeTransport`). SDK imported lazily; `build_classifier` returns None when no key / SDK missing; any call error abstains to sentinel. Flags by confidence. New categories → `is_active=false`, `proposed_by='claude_api'`. Logs scrubbed request+response to a `claude_api` `transaction_event`.
- **Cost-safety wiring**: AI runs at **ingest only when a key is set AND `claude_auto_classify` is on** (default off); **"Re-run rules" never calls AI**; a per-row **"Ask AI"** button (`POST /api/transactions/{id}/classify`, force) is the explicit one-row path.
- **AI settings API** (`/api/ai`, `ai_api.py`): key set/clear (write-only + last-4 hint), model dropdown (Sonnet 4.6 default / Haiku 4.5 / Opus 4.8), auto-classify toggle. Registered in `main.py`.
- **Frontend**: a new **Settings** tab (`SettingsPanel.tsx`) for the key + model + auto-classify; the Why panel gained an **"Ask AI"** button + a collapsible "what was sent / what came back" viewer; the `claude_api` source already labelled "AI suggestion".
- **`anthropic` added to `backend/pyproject.toml`** — run `make setup` (or `pip install -e backend`) before exercising AI live.
- **Verified**: 89/89 pytest (added `test_scrub.py` + `test_claude_classify.py`: scrub contract, canonical/proposal mapping, personal→sentinel, business→building, confidence→flag, abstain-on-error, never-overrides-manual, audit event, key-missing/SDK-missing → None; plus the bulk-confirm test below), `tsc` + `vite build` clean. **Not yet** clicked through in a browser, and **not yet exercised against a live key** (the real `AnthropicTransport.call` is only run behind the operator's key).

### Slice 1A.9 follow-ups (2026-06-13, trainer feedback during testing)
- **Bulk per-axis confirm** (`POST /api/transactions/confirm-bulk`, `BulkConfirmBody{ids, category, cost_center}`): select many yellow rows and accept their current *inferred* tags as-is on **one axis at a time** → green. The grid's bulk toolbar gained **"Confirm current: ✓ Category / ✓ Cost center"**. Deliberately per-axis: confirming the category of, say, many Uber rides locks (and learns) the category while leaving each row's cost center untouched — rides can belong to different people on the same category. Single-row confirm already supported per-axis (`ConfirmBody{category, cost_center}`); this is the bulk equivalent (`_apply_confirm` shared by both). The learned vendor map remains **category-only** — cost center is never auto-learned — so the two confirmations never bleed together.
- **"Ask AI" 400 made precise**: the per-row classify endpoint now distinguishes *no key set* ("Add an Anthropic API key in Settings → AI") from *SDK missing* ("Install it with `make setup`"), and a forced call that the API couldn't fulfill returns a clear 502 instead of a silent no-op (`classify_txn` now returns a `ClassifyOutcome{changed, errored}`). The earlier bare "400 Bad Request" the trainer saw was the no-key guard firing — **set a key in Settings → AI and run `make setup`** to enable it.
- **Packaging fix for `make setup`**: newer setuptools refused the flat backend layout ("Multiple top-level packages discovered: app + migrations"). Added `[tool.setuptools.packages.find] include = ["app*"]` to `backend/pyproject.toml` so only `app` (and subpackages) is the importable package — `migrations/` is Alembic's path-loaded script dir, never imported. `make setup` now builds the editable install cleanly and installs `anthropic` (0.109.1 verified; `messages.parse` present).
- **Bulk "Ask AI"** (2026-06-14, trainer-requested after live AI tested working): the grid's selection toolbar gained a **🤖 Ask AI** button → `POST /api/transactions/classify-bulk {ids}`. Uses **`force=True`** (fixed 2026-06-15 — see below), so it re-classifies every non-manual axis of the selected rows; the classifier is built once and the cached system prompt is reused across the batch. Result toast: "AI categorized X; Y kept (manual); Z failed." Workflow: filter (e.g. to red, or one merchant) → select-all → Ask AI. The per-row Why-panel "Ask AI" also forces. 101/101 pytest (bulk-classify: reclassifies-non-manual-skips-manual, 400-without-key).
  - **Fix (2026-06-15):** bulk Ask AI originally used `force=False` (sentinels only), so selecting *yellow/inferred* rows classified 0 of them and looked broken. Now `force=True` like the per-row button — an explicit selection is explicit intent; manual edits are still never touched, and cost is bounded by the selection + the confirm dialog.
  - **"Unique merchants" view toggle (2026-06-15):** a grid toggle collapses the view to one row per merchant (frontend dedup on the backend's merchant key). The cost-efficient AI workflow: toggle Unique → select-all → **Ask AI** (one paid call per merchant, not per transaction) → review → **✓ Confirm category** → the learned-vendor-map propagation fills the duplicate rows' category. (Cost center stays per-row — it's not merchant-deterministic.) Pure frontend; no backend change.
  - **Rules tab: search + drag-reorder (2026-06-21):** each section ("Your rules", "Location rules", "Learned from your confirmations") gets its own **search box** and **drag-to-reorder** (reusing the `SortableList` primitive). Reorder is **cosmetic/display-only** (decision logged) — a new `sort_order` column (migration 0009) on `categorization_objects`/`geography_rules`/`learned_vendor_map`, set by `PUT …/reorder` endpoints; lists order by `(sort_order, id)`. Matching is unchanged (rule precedence still specificity/priority; learned still matches by exact merchant). Drag is **paused while a section's search is active** (reordering a filtered subset would scramble hidden rows). 103/103 pytest (added rules-reorder test).
  - **Concurrency + progress bar (2026-06-18):** bulk AI was slow because it classified rows sequentially (up to 2 API calls each, back-to-back). `ClaudeClassifier` is now split into `_plan` (DB) → `_decide` (network, no DB — thread-safe) → `_apply` (DB), and `classify_many` runs the `_decide` calls through a `ThreadPoolExecutor` (cap `_BULK_CONCURRENCY=6`) while keeping all DB writes serial (SQLCipher is single-connection, so parallel writes aren't safe). The grid sends the selection in **chunks of 12** so it can show a **progress bar** (`done/total`) with a **Cancel** button; each chunk is classified concurrently server-side. ~6× faster, partial progress persists per chunk. 102/102 pytest (added `classify_many` batch test).

### Slice 1A.10 — Flag dock build-out (committed, `dad63ec`)
- **Coverage-aware overdue detection** (`app/dock.py`): a recurring bill is flagged overdue only when it has appeared before, one period past its last sighting is covered by imported data, and no matching charge landed in that window — so un-imported months never false-alarm. Cadence from `frequency` (custom skipped), projected via `add_months`; "matching charge" = a transaction tagged by that rule. `today` injectable for tests.
- **Snooze** (`dock_snoozes` table, migration 0008): per dock entry (`recurring:<rule_id>`), 1wk/1mo, auto-reactivates on expiry.
- **Expandable dock** (`FlagDock` in `TransactionsGrid.tsx`): count chips + Review/All presets (kept) + an "⚠️ N overdue" toggle revealing overdue bills (snooze/unsnooze) and a per-entity red/yellow breakdown; clicking an entity filters the grid to that cost center (new `cost_center_id` on the list + flag-counts endpoints) with a clearable chip. 60s refresh timer.
- **Dock API** (`/api/dock`, `dock_api.py`): GET dock, snooze, unsnooze. Registered in `main.py`.
- **Rule "test against last 50"** (`POST /api/rules/preview`): dry-runs the match grammar (reuses `categorizer.matches`) against recent transactions → matched count + samples; the rule form shows it live (debounced).
- **Stale-categorization queue dropped** (decision logged): kept the current one-click auto-apply on rule save (preserves manual edits already), skipped §3.6's queue. **Supersedes** §3.6 for Phase 1A.
- **Verified**: 101/101 pytest (added `test_dock.py`: coverage-aware overdue, snooze + expiry, expected-card coverage, custom-skipped, never-seen, entity grouping, rule preview match + invalid-regex), `tsc` + `vite build` clean. **Not yet** clicked through in a browser.

## What's in progress

Nothing uncommitted — 1A.10 is committed (`dad63ec`). **Still to exercise by hand:** click through the dock in a browser (overdue alerts need a recurring rule with real history + coverage), and the 1A.9 AI fallback against a live key (Settings → AI → key → Ask AI).

## What's next

**Slice 1A.11 — Per-entity dashboards** (the last Phase 1A slice). Per `docs/architecture.md` §5.4:
- Per-entity dashboard view for personal + business cost centers.
- Personal: stacked-bar spend by category (30/90/365 days).
- Business: running negative tally since `reconciliation_start_date` + 90-day cumulative sparkline.

### Deferred (carry forward)
- **Server-side AG Grid row model** for >5k rows — the list endpoint already paginates; the grid loads up to 1000 client-side. Swap in the infinite/server row model when real volume warrants.
- **Group-by** and URL-param filter persistence in the grid.
- **Per-account scoping of the learned vendor map** (§3.1's optional `account_id?` key) — the map is global for now.
- **Search-as-you-type** category/cost-center editor — DONE 2026-06-08 (`SearchSelectEditor.tsx`, custom Community editor).
- **"Why?" side panel** — DONE in 1A.7 (`TransactionPanel.tsx`).

## Known issues / open questions

These are non-blocking and live in `docs/architecture.md` §14:

- **#2 First ingestion adapter bank** — **RESOLVED 2026-06-05 → Bank of America** (see `docs/decisions.md`). Diverged from the doc's Chase recommendation per trainer's available data.
- **#3 Anthropic model default** — **RESOLVED 2026-06-13 → Sonnet 4.6** (operator-switchable in Settings). Two-tier Haiku/Sonnet pass deferred past Phase 1A.
- **#9 MSI signing** — recommend click-through for Phase 1B. Resolve at slice 1B.2.
- Remaining open questions (#1, #4–#8) tied to later slices.

## Forward compatibility notes

- **Multi-project capability** is documented as a deferred future capability in `docs/architecture.md` §13.8 (decision log: 2026-06-04). No code change required now — `app/config.py` already derives paths from `data_dir`, which is the right factoring. Slice 1A.3+ should continue to access the DB path via `settings.db_path` and never hardcode a fixed location.

## Notes for next session

- The migration runner runs on every `/unlock`. If a future migration needs irreversible behavior, gate it explicitly — the current Alembic config has no protection against multiple unlocks running migrations in sequence (it's a no-op once applied).
- **Migrations run to 0009**: `0003` accounts.sort_order, `0004` categorization_objects (rules), `0005` rule axes nullable, `0006` learned_vendor_map, `0007` secrets, `0008` dock_snoozes, `0009` display sort_order on rules/geography/learned. A fresh DB applies 0001→0009 on first unlock. (1A.8 added no migration — `geography_rules` was already in `0001` with matching columns; it only started populating `transactions.location_city`/`location_state`.)
- **`make setup` must be re-run for 1A.9** — `anthropic` is now a backend dependency. The app boots without it (lazy import → AI disabled), but live AI needs the SDK installed.
- **Cascade ordering (as built through 1A.9)**: category axis = recurring → one-off → learned vendor map → **Claude API** → sentinel. Entity axis = recurring → one-off → **geography** → **card default** → **Claude API** → sentinel. The rules/learned/geography/card-default part is `categorizer.categorize(facts, rules, learned_map, sentinels, geo_rules)` (pure, no network); the Claude layer is a **separate post-step** (`claude_classify.ClaudeClassifier.classify_txn`) that only fills axes still on a sentinel, so the pure cascade stays network-free and `_recategorize_one` ("Re-run rules") never calls the API. Claude fires at ingest only behind the `claude_auto_classify` toggle, and per-row via `POST /api/transactions/{id}/classify`.
- **Confirming a category teaches + propagates**: `transactions_api._learn_vendor_category` upserts the map (keyed by `categorizer.merchant_key`, lowercased/collapsed); `_propagate_learning` then re-applies the cascade to other non-manual rows with the same merchant (matched via `lower(transactions.merchant)`). Same-merchant matching assumes `merchant` is already whitespace-collapsed (it is, from `best_effort_merchant`).
- **Dedupe key formula changed mid-1A.3** (added the reference/occurrence discriminator). If a real BofA file was imported *before* this change, re-importing it now would duplicate (old vs new hashes differ). Before importing real data fresh, run `make reset-dev-db` to start clean. No production data exists yet, so this is a dev-only concern.
- **Reusable list pattern**: new list panels should use `components/common/SortableList` + `confirmCascadeDelete` and expose a backend `PUT …/reorder` + a `sort_order` column, rather than re-implementing drag/delete.
- **Manual-override is the one edit path** (now realized): the Why side panel, grid inline edits, and bulk all go through `PATCH /api/transactions/{id}` / `POST /api/transactions/bulk` / `…/confirm`, which is what stamps manual_user/green, writes audit events, AND teaches the learned vendor map. Future edit surfaces should reuse these, not invent their own.
- **AG Grid bundle**: the vendor JS is ~1.4 MB (≈400 kB gzipped) — `vite build` warns about the 500 kB chunk limit. Fine for a bundled desktop app; if it matters later, lazy-load the grid for the Workspace view or set `build.chunkSizeWarningLimit`.
- The grid reads `categories`/`cost-centers` with `include_sentinels:true, only_active:true` so a row's current sentinel value is always a valid dropdown option (else `agSelectCellEditor` shows blank).
- The grid (1A.4) will need the categories list available before render — the categories endpoint is already in place; just plug it into the AG Grid value-list editor.
- **BofA `Address` is preserved inside `description_raw`** (the suggested mapping joins `Payee` + `Address`). The location parser (1A.8) reads it back out: it strips the extracted merchant prefix (the `Payee` part) and parses the trailing `Address` (`"CITY ST"`), so `location_city`/`location_state` are now populated at ingest and back-filled on Re-run for older rows.
- **Force-import** salts a duplicate's dedupe key as `…:forced:{source_file_id}:{row_index}` so the UNIQUE constraint holds. Re-forcing the same file always creates a fresh copy (each upload is a new `source_file`), which matches the explicit "import as new" intent.
- The frontend keeps the uploaded file's text in memory so "Force-import as new" re-submits without re-reading the file. If 1A.4 moves upload into the grid surface, preserve that.
- `httpx` is now in the venv (it's already in `backend[dev]`) because Starlette's `TestClient` needs it; `make setup` installs the dev extras.
- `build/seed.db` is still the canonical input for the Phase 1B MSI build. Only Track B (slice 1B.1) writes it.
- The setup wizard's "Categories" step is a read-only review — full CRUD lives in Settings → Categories. If you want add/rename to be available inside the wizard, that's a tiny change.
- The reconciliation_start_date default in the wizard is "first day of the current month" — adjust if the trainer prefers a different anchor.
