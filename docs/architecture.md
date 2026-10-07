# Architecture

This document captures the agreed system design for the Family Office Expense Reconciliation Tool. It sits on top of `docs/house-rules.md` (constraints) and `docs/decisions.md` (settled choices); nothing here re-litigates those. After approval, this becomes the reference for the build phases tracked in `docs/current-status.md`.

## Status

Revised and approved 2026-06-04. Phase 1A build begins at slice 1A.1 (Section 9A); Phase 1B (slices 1B.1–1B.3) follows only after Phase 1A has been lived in on real data for several weeks.

Later revisions are logged in `docs/decisions.md`; the largest since approval: Phase 2 reconciliation pulled ahead of 1B packaging (2026-06-21); amount styles for bank sign conventions (§2.3, 2026-10-05); the Phase 3 bank-feed plan rewritten after an audit (§11, 2026-10-05). Current phase and gates: `docs/current-status.md`.

## Interpretive refinements from the planning session

Five refinements adopted explicitly during planning, called out where they appear in the relevant sections:

- A sentinel `unassigned` cost center is a real, populated value of `cost_center` — that's how we honor "no untagged state" without blocking ingest when the categorizer is unsure.
- Flags are stored as **two sub-flags** per transaction (`category_flag`, `entity_flag`), each green/yellow/red. The colour displayed in the UI is `max(category_flag, entity_flag)`. The per-transaction "why?" view shows them separately, so the operator can see exactly which axis is shaky.
- "Soft" card defaults are advisory only. Every credit-card transaction goes through full categorizer inference; the card's `default_cost_center` is a prior, not an override. A transaction that disagrees with its card's default is yellow-flagged on the entity axis.
- **The category cascade runs before the entity cascade**, and the entity cascade can read the category result. This is what lets category-specific geography rules like `(NYC, Travel) → Joint` fire. Geography rules are a first-class third rule kind (alongside one-off rules and recurring expectations), stored in their own table and editable in the same Rules UI.
- **There are two distinct users in this system's lifecycle.** The trainer (Curtis, on Mac) trains the system locally using historical Excel data, then ships a preconfigured Windows installer to a non-technical primary operator who runs it day to day. The daily UI is therefore designed around the operator's loop (upload CSV → inspect grid → correct flagged cells), not around the trainer's workflow. The historical-Excel import (Section 8) is a dev/training tool, not part of the shipped operator experience.

---

## 1. Cost centers and accounts

### 1.1 Entities (cost centers)

A single `cost_centers` table holds both personal and business entities, with a `kind` discriminator.

| column | type | notes |
|---|---|---|
| `id` | INTEGER PK | |
| `kind` | TEXT | `'personal'` or `'business'` |
| `name` | TEXT UNIQUE | display name |
| `slug` | TEXT UNIQUE | stable identifier used in deposit-description matching (Phase 2) and in URLs |
| `is_active` | BOOLEAN | soft-delete / archive |
| `notes` | TEXT | free-form (e.g. address for a building, role for a person) |
| `created_at`, `updated_at` | TIMESTAMP | |

Seeded rows (Phase 1 setup):
- Personal: `Francis`, `Peggy`, `Curtis`, `Jarett`, `Joint` (= Francis + Peggy household-shared)
- Personal sentinel: `Unassigned-Personal` (used when categorizer can't pick a person and personal-vs-business has already been decided as personal)
- Business: one row per building, user-entered during setup
- Business sentinel: `Unassigned-Business`
- Cross-axis sentinel: `Needs-Review` (used when even personal-vs-business is uncertain; always paired with a red flag)

Sentinels are real rows with `is_active = true` and `kind` set, but their `slug` (`unassigned-personal`, `unassigned-business`, `needs-review`) is reserved — the UI prevents the user from deleting or renaming them and dashboards optionally hide them.

### 1.2 Accounts (cards + central account)

A single `accounts` table holds every credit card plus the one central reimbursement account (Phase 2).

| column | type | notes |
|---|---|---|
| `id` | INTEGER PK | |
| `kind` | TEXT | `'credit_card'` or `'central'` |
| `display_name` | TEXT UNIQUE | e.g. "Chase Sapphire — Mom" |
| `bank` | TEXT | e.g. "Chase", "BofA" — used by ingestion adapters |
| `last4` | TEXT | last four of the card / account — used for duplicate detection across CSVs |
| `default_cost_center_id` | FK cost_centers | optional; the soft prior for entity inference. NULL for shared cards and for the central account. |
| `is_active` | BOOLEAN | |
| `notes` | TEXT | |
| `created_at`, `updated_at` | TIMESTAMP | |

There is exactly one row with `kind = 'central'`. A `CHECK` constraint enforces this in Phase 2; in Phase 1 the row simply doesn't exist yet.

### 1.3 How transactions reference them

Every transaction (next section) has:
- `account_id` → which card/account the line came from (always populated, set at ingest)
- `cost_center_id` → which cost center the spend is attributed to (always populated; can be a sentinel)
- a derived `is_business` boolean (true if `cost_center.kind = 'business'`) so personal/business is not stored redundantly

### 1.4 Column-mapping memory

A `csv_column_mappings` table remembers how each account's CSV columns map to the normalized schema, keyed by `(account_id, mapping_signature)` where `mapping_signature` is a hash of the CSV header row. First successful import for an account defines the default; later imports auto-apply it if headers match and prompt the user otherwise.

---

## 2. Normalized transaction schema

A single `transactions` table holds every line from every source.

| column | type | notes |
|---|---|---|
| `id` | INTEGER PK | |
| `account_id` | FK accounts | NOT NULL |
| `posted_date` | DATE | the bank's posted date |
| `transaction_date` | DATE | the bank's transaction date if distinct, else equal to posted_date |
| `amount_cents` | INTEGER | signed integer cents. Negative = money out, positive = money in. |
| `currency` | TEXT | ISO code; defaults to `'USD'` |
| `description_raw` | TEXT | the bank's description, unedited |
| `description_normalized` | TEXT | lowercased, whitespace-collapsed; used for matching |
| `merchant` | TEXT | best-guess merchant name extracted from description |
| `location_city` | TEXT | parsed when present |
| `location_state` | TEXT | parsed when present |
| `category_id` | FK categories | NOT NULL; may point to the sentinel `Uncategorized` |
| `cost_center_id` | FK cost_centers | NOT NULL; may point to a sentinel |
| `category_flag` | TEXT | `'green'` \| `'yellow'` \| `'red'` |
| `entity_flag` | TEXT | `'green'` \| `'yellow'` \| `'red'` |
| `flag_color_effective` | TEXT GENERATED | max of the two; the dock and per-row UI use this |
| `categorizer_source` | TEXT | one of: `'recurring_expectation'`, `'one_off_rule'`, `'learned_vendor_map'`, `'feed_category'` (Phase 3, deferred — §11.1), `'geography_rule'`, `'card_default'`, `'claude_api'`, `'historical_seed'`, `'manual_user'`, `'sentinel'` |
| `categorizer_ref_id` | INTEGER | id of the matched rule / expectation / lookup row; NULL for API/manual/sentinel |
| `categorizer_explanation` | TEXT | for API/heuristic sources, the short rationale string; for rule-based, NULL |
| `categorizer_confidence` | REAL | 0.0–1.0; used to gate green/yellow/red on the category axis |
| `entity_source` | TEXT | same enum as `categorizer_source` |
| `entity_ref_id` | INTEGER | |
| `entity_explanation` | TEXT | |
| `entity_confidence` | REAL | |
| `source` | TEXT | **Provenance only** — how the row arrived: `'csv_credit_card'`, `'csv_central'`, `'excel_historical'`, `'manual'`, `'bank_feed'` (Phase 3). Behaviour that depends on the account (e.g. central-account handling) keys on `accounts.kind`, not on this column (decision 2026-10-05, D9). |
| `source_file_id` | FK source_files | which CSV / Excel file produced this row |
| `teller_category_raw` → `feed_category_raw` | TEXT | Phase 3 only (renamed in the Phase 3 migration; always NULL until then): the bank-feed provider's raw category string, stored for diagnostics and the §11.1 evaluation. Never displayed as the user-facing category. |
| `dedupe_key` | TEXT UNIQUE | see below |
| `created_at`, `updated_at` | TIMESTAMP | |

**Dedupe key.** A SHA-1 of `(account_id, posted_date, amount_cents, description_normalized, discriminator)`. UNIQUE at the DB level. Re-importing the same CSV is a no-op. The `discriminator` distinguishes a genuine duplicate charge from a file re-import (decision log 2026-06-05): it is the bank's per-transaction **reference number** when the CSV provides one (mapped via the column mapping's optional `reference` field), else the row's **occurrence index among identical rows within the same file** (`#0`, `#1`, …). This means two genuinely distinct same-day/same-amount/same-merchant charges (e.g. two equal subway fares) both import, while re-uploading the same statement still dedupes. The earlier behavior — "the second identical row is treated as a duplicate" — is superseded; the `Force-import as new` affordance below remains for the rare case of forcing a copy beyond what the file itself contains.

**Dedupe across sources (Phase 3, decision 2026-10-05 D4).** The key above cannot match a CSV row to the same charge delivered by a bank feed (the description text and reference/id differ). So: bank-feed rows use their own key, `sha1("feed", account_id, provider, provider_txn_id)`; each feed-linked account has a **cutover date** (`accounts.feed_start_date`) — feed rows before it are dropped, so CSV covers history and the feed covers what follows; and a CSV row dated on/after the cutover gets a **probable-duplicate** check (same account, same amount, date within ±3 days of an unmatched feed row), surfacing in the same *View skipped → Force-import* panel.

**Dedupe visibility (mandatory).** Silent dedupe is unacceptable — a dropped row is indistinguishable from no row, and the operator should never lose a row they intended to import without being told. Every CSV upload therefore produces an explicit result toast:

> *"Imported X new rows; Y rows skipped as duplicates."*

When `Y > 0`, the toast includes a **"View skipped"** link that opens a small panel showing the skipped rows verbatim from the source CSV — date, description, amount — alongside a per-row **"Force-import as new"** button. Force-import bypasses the dedupe key for that one row and writes it into the DB. The skipped-rows panel is also reachable from the grid's import-history view (slice 1A.4), so the operator can revisit a past upload's dedupe outcomes at any time.

Acceptance criteria for both slice 1A.3 (first ingestion adapter) and slice 1A.4 (grid MVP) require the result toast and the View-skipped panel to behave exactly as described.

### 2.1 Categories

A `categories` table with: `id`, `name`, `slug`, `is_active`, `is_sentinel`, `proposed_by` (NULL for canonical, otherwise `'claude_api'` or `'user'` — proposals must be approved before going live), `sort_order` (integer; manual ordering controlled from the Categories panel).

A sentinel `Uncategorized` exists for the same reason as `Unassigned-Personal`/`Unassigned-Business`: it lets the schema enforce NOT NULL on `category_id` while still allowing ingest to proceed when the categorizer is unsure.

**Lifecycle affordances** (see `docs/decisions.md` 2026-06-04 entry):

- **Deactivate** (`is_active = false`) — reversible; row stays in the DB; existing transactions tagged with it keep their tag and still display the name; only the grid's inline-edit dropdown filters it out.
- **Bulk reassign** (`POST /api/categories/{from}/reassign-to/{to}`) — moves every transaction tagged with the source category to the target in a single atomic update. Available on every row including the sentinel (lets the operator empty `Uncategorized` into a real category in one click).
- **Delete** — by default blocked when transactions still reference the row (returns 409 with the count). With `?cascade=true` (offered to the operator in the panel's confirm dialog) it also deletes the tagged transactions; transactions are recoverable by re-uploading the source CSV because the dedupe slot is freed. Sentinels are never deletable in either mode.

Every category listing includes a `transaction_count` for the panel to surface "N tagged" inline and to decide which affordances to expose per row.

### 2.2 Source files

A `source_files` table tracks every uploaded CSV/Excel: `id`, `account_id` (NULL for Excel), `filename`, `sha256`, `uploaded_at`, `coverage_start`, `coverage_end`, `row_count`. Used by Phase 2's CSV-coverage gating and by Phase 1's "what have I imported?" view. In Phase 3 each successful bank-feed sync also writes a row (`filename = "<Provider> sync <date>"`, `coverage_end` = sync date − a configurable settle margin), so coverage gating and the coverage timeline work unchanged for fed accounts (decision 2026-10-05 D7).

### 2.3 Sign convention enforcement

How a file writes money in vs money out is the saved column mapping's **amount style** (decision 2026-10-05), chosen in the import form and remembered per card + layout:

- `signed` — one amount column, money out already negative (Bank of America, most banks);
- `positive_out` — one amount column, money out written positive (many card issuers);
- `debit_credit` — separate Debit (money out) and Credit (money in) columns; magnitudes are used.

A `CR`/`DR` suffix is authoritative (DR = out, CR = in) and a trailing minus (`82.34-`) is negative. Each ingestion adapter supplies only the *suggested* style for a new layout (`flip_sign`); a mapping saved without a style uses that default. Unit tests assert "charges land negative and credits land positive" **for every amount style** (`tests/test_amount_styles.py`) and for each registered adapter; a recorded, anonymized sample file per real bank the family uses is added as one is obtained. Because a wrong style inverts every tally, a credit-card file in which most rows come out as money in triggers a plain-language warning in the live preview and the import result, with an *Undo & fix the mapping* action.

### 2.4 Costco / Amazon item annotations — out of scope for Phase 1

Item-level review of Costco/Amazon receipts (splitting business items out of mixed personal purchases) is **deferred entirely from Phase 1** — both Phase 1A and Phase 1B. The previously-proposed `transaction_annotations` table is not built, and the historical Excel wizard (slice 1B.1) does not link Costco/Amazon item rows to parent transactions.

Item-level handling re-enters scope only when transaction splits become a first-class concept, which is no earlier than after Phase 2. Until then, a multi-item Costco charge keeps its original cost-center tag and counts toward whichever entity its parent transaction is attributed to; partial business attribution of a personal purchase is not modeled.

This is a conscious deferral: building annotation infrastructure for a feature that may end up subsumed by a real splits model would be wasted work, and the historical import gains nothing from item-level review that the trainer can't do offline.

---

## 3. Categorization decision flow

For each newly ingested transaction, the categorizer runs **two sequential cascades**: first the **category cascade** (fills `category_id`), then the **entity cascade** (fills `cost_center_id`). The entity cascade can read the just-determined category — this is what lets rules like "NYC + Travel → Joint" fire correctly. Each cascade short-circuits as soon as a definitive answer is reached.

### 3.1 Category cascade (runs first)

1. **Recurring expectations** — match on vendor pattern + amount range + (optional) account constraint. If exactly one matches, `category` is filled from the expectation. Source = `'recurring_expectation'`, confidence 1.0, green.
2. **One-off rules** — explicit user-authored rules; same match grammar plus optional location and category-pre-conditions (the category cascade ignores the category condition since category isn't decided yet — but the rule may still match on vendor/amount/account/location). On match, sets category.
3. **Learned vendor → category map** — auto-grown from confirmed transactions, keyed on `(merchant_normalized, account_id?)`. On match, green if confidence ≥ 0.9, else yellow. Source = `'learned_vendor_map'`.
4. **Bank-feed category hint** (Phase 3 candidate — **deferred**, decision 2026-10-05 D12; absent today) — if the transaction came from a bank feed and the provider's category maps cleanly to one of our canonical categories, use it. Source = `'feed_category'`, confidence yellow-tier (0.65–0.85). The provider's raw category is stored in `feed_category_raw` from Phase 3 day one regardless; whether this layer is built is decided by the §11.1 evaluation. The user-facing category is always one of ours.
5. **Claude API fallback** — scrubbed payload (merchant text, amount, date, optional location) → category proposal. May propose a new category (stored `is_active = false` until approved). Source = `'claude_api'`, flag by confidence.
6. **Sentinel** — falls through to `Uncategorized` with red flag.

### 3.2 Entity cascade (runs second, after category is known)

1. **Recurring expectations** — if the recurring expectation that matched in 3.1 also specifies a cost center, fill it. If the matched expectation says "expected card = X" but the transaction is on a different card, the `entity_flag` is upgraded to yellow with explanation "matched recurring expectation on unexpected card."
2. **One-off rules** — rules whose full match criteria (vendor + amount + account + **location** + **category**) match the now-categorized transaction. This is where the NYC+Travel→Joint pattern lives.
3. **Geography rules** — a dedicated table of `(location condition, optional category condition, → cost_center, priority)` rows, configured per-person during setup and extensible from the rules UI. Most-specific wins (a rule with both location and category beats one with location only). Source = `'geography_rule'`. Flag is **at most yellow** regardless of confidence — geography is always reviewable.
4. **Card default** — if still unfilled, take the card's `default_cost_center_id` if non-NULL. Source = `'card_default'`, `entity_confidence = 0.6`, `entity_flag = 'yellow'`. The card default is a soft prior, never an override — if any earlier layer fired, it wins.
5. **Claude API fallback** — only invoked when the entity cascade really can't decide and the category cascade above already used the API or didn't need to. The API receives: merchant text (scrubbed), amount, date, location, the resolved category, and the *kinds* of available cost centers (`'personal'` / `'business'` with anonymised business slugs like `Building-1`). It returns a `personal`-or-`business` decision plus, for business, which building. **It is never asked which family member.** Source = `'claude_api'`, flag by confidence.
6. **Sentinel** — falls through to `Unassigned-Personal`, `Unassigned-Business`, or `Needs-Review` (depending on whether the API or any earlier layer determined personal/business). Red flag.

### 3.3 Geography rules table

Real CSV descriptions are messy: a charge in New York City might surface as "NYC", "NEW YORK", "BROOKLYN", "MANHATTAN", "QUEENS", or "BRONX" depending on the merchant and the bank's formatter. A strict equality match against a single canonical city string would miss a meaningful fraction of charges that should resolve to the same person. Geography rules therefore carry a list of accepted city variants per rule.

State abbreviation handling is **not** the rule's job — see §3.3.1. The parser normalizes `New York → NY` (and the reverse) once, so each rule's `match_state` is always a 2-letter code.

A `geography_rules` table:

| column | type | notes |
|---|---|---|
| `id` | INTEGER PK | |
| `match_city` | TEXT | nullable; the canonical display name for this rule's location (e.g. `"New York"`) |
| `match_city_variants` | TEXT (JSON) | nullable; additional accepted city strings, case-insensitive (e.g. `["NYC", "Brooklyn", "Queens", "Manhattan", "Bronx"]`) |
| `match_state` | TEXT | nullable; canonical 2-letter state code (e.g. `"NY"`); the parser produces 2-letter codes always |
| `match_category_id` | FK categories | nullable; if set, rule only fires when category cascade resolved to this category |
| `cost_center_id` | FK cost_centers | required |
| `priority` | INTEGER | higher = more specific = wins; default computed from "how many match conditions are set" |
| `is_active`, `notes`, `created_at`, `updated_at` | | |

**Match logic.** Given parsed location `(parsed_city, parsed_state)`:

- `parsed_state` must equal `match_state` (or `match_state` is NULL).
- `parsed_city.lower()` must be in `[match_city.lower()] ∪ {v.lower() for v in match_city_variants}` (or both `match_city` and `match_city_variants` are NULL).

Seeded during the setup wizard from each person's home location: `(match_city="New York", match_city_variants=["NYC","Brooklyn","Queens","Manhattan","Bronx"], match_state="NY") → Curtis` at priority 1. The setup wizard explicitly prompts for the variants list: *"Curtis lives in: New York, NY. Also accept (one per line): NYC / Brooklyn / Queens / Manhattan / Bronx."*

The user can then add overrides like `(match_city="New York", match_city_variants=["NYC",...], match_state="NY", match_category=Travel) → Joint` at priority 2 (auto-assigned higher because of the extra condition).

Geography rules are editable from the rules UI's flat view (Section 5) as a third rule kind alongside one-off rules and recurring expectations.

### 3.3.1 Location parsing utility

Lives in the categorizer pipeline upstream of the geography-rules layer. Responsibilities:

- Extract `(parsed_city, parsed_state)` from `description_raw` using regex patterns for the common formats US banks emit (`"... CITY ST"`, `"... CITY, ST ..."`, etc.).
- **Normalize state to a canonical 2-letter code.** Accepts both `"NY"` and `"New York"` as input, emits `"NY"`. The full bidirectional mapping (50 states + DC) lives in the parser, not in any rule. State normalization happens exactly once, here, at ingest.
- Preserve `parsed_city` as the raw extracted string (e.g. `"BROOKLYN"`) for downstream variant-match comparison; case-insensitive matching is the rule layer's responsibility.
- If parsing fails (no recognizable location), returns `(None, None)` and the geography-rules layer is skipped.

The output `(parsed_city, parsed_state)` is also stored on the transaction as `location_city`, `location_state` (per §2's schema), so the side panel and audit trail can show it later without re-parsing.

### 3.4 Confidence → flag mapping (per axis)

| confidence | flag |
|---|---|
| ≥ 0.9 | green |
| 0.6 – 0.89 | yellow |
| < 0.6 | red |

Exceptions:
- Any location- or card-default-derived entity tag is **at most** yellow regardless of nominal confidence.
- Sentinels carry a fixed flag colour by *kind* (refined 2026-06-08, see decision log): `Uncategorized` and `Needs-Review` are **red** (a decision is missing — no category, or personal-vs-business undecided); `Unassigned-Personal` and `Unassigned-Business` are **yellow** (a to-do — the side is known but the specific person/building isn't). This holds wherever a sentinel lands, at ingest or by manual edit. The canonical map lives in `app/models.py` (`SENTINEL_FLAG_COLOR`).
- Any axis filled by user manual edit to a **real** (non-sentinel) category/cost-center is green (the user is the authority); a manual edit to a sentinel takes that sentinel's colour above.

### 3.5 Concurrency / multiple matches

**Within a single layer (same kind, multiple matches).**
- Recurring expectations: pick the one with the **narrowest amount range**; if still tied, pick the one with the most specific account constraint (specific account beats "any"). If still tied, raise a yellow flag and log a "rule conflict" event in `transaction_events` (a small audit table; `id`, `transaction_id`, `kind`, `payload_json`, `created_at`).
- One-off rules: same precedence rule.

**Across layers (inter-kind precedence).** When two layers of the same cascade could each fill the same axis, the higher-precedence layer wins. The cascade order itself (Sections 3.1 and 3.2) encodes this, but the rule is worth stating explicitly so it isn't lost when someone reads the layers in isolation:

- *Category cascade:* recurring expectation > one-off rule > learned vendor map > (bank-feed category — Phase 3, deferred) > Claude API.
- *Entity cascade:* recurring expectation > one-off rule > geography rule > card default > Claude API.

Concrete examples that the implementation must honor:
- A one-off rule that matches a transaction wins over a learned-vendor-map entry that also matches the same transaction, even if the learned map's confidence is higher. The one-off rule is the user's deliberate authorial intent; the learned map is inference.
- A recurring expectation that matches a transaction wins over a one-off rule that also matches it. Recurring expectations are the most specific user-authored object (vendor + amount range + schedule + cost center all aligned).
- A geography rule that matches a transaction wins over the transaction's card-default cost center, even when the card's default cost center would be a confident pick. Geography is more specific than "this is whose card."

Manual user overrides (a tag set via the side-panel override or grid inline edit) trump everything — they're recorded as `*_source = 'manual_user'`, `*_confidence = 1.0`, green flag, and the cascade is not re-run for that transaction unless the user explicitly asks for it.

### 3.6 Re-categorization

When a user edits a recurring expectation or rule, transactions that previously matched it are **not** silently re-categorized. Instead, those transactions are added to a "stale categorization" review queue in the flag dock as yellow. The user can apply the new categorization in bulk or per row. This keeps the audit trail intact ("this transaction was originally categorized by rule X version 1, now potentially affected by rule X version 2").

---

## 4. Primary daily workspace — the transactions grid

The grid is the centerpiece of the shipped application. The daily operator lives in it: upload a CSV, look at the grid, correct flagged cells, done. Dashboards and the rules UI are secondary surfaces reached when something needs deeper attention.

### 4.1 Technology choice

**AG Grid Community** (React adapter). Free, virtualizes tens of thousands of rows, and supports inline cell editing, multi-row selection, per-column filters, group-by, sticky columns, and clipboard paste out of the box. Every Excel-like behavior listed below maps to a documented AG Grid feature; we are not building a grid from scratch.

### 4.2 Columns (left to right)

| # | Column | Behavior |
|---|---|---|
| 1 | Flag | Colored pill (green / yellow / red), derived from `flag_color_effective`. Sortable; filter dropdown with "Show red only / yellow & red / green only" presets. |
| 2 | Date | `posted_date`. Sortable; range filter. |
| 3 | Account | Chip showing bank + last4. Multi-select filter. |
| 4 | Merchant | Extracted `merchant`. Text filter. |
| 5 | Description | `description_raw`, truncated. Hover or click to expand. Text filter. |
| 6 | Amount | Right-aligned, signed dollars. Range filter. |
| 7 | Category | **Inline-editable dropdown.** Search-as-you-type over canonical categories. ENTER commits, ESC cancels. Multi-select filter. |
| 8 | Cost center | **Inline-editable dropdown.** Grouped Personal / Business. Same edit behavior. Multi-select filter. |
| 9 | Person/Business | Derived badge from `cost_center.kind`. Read-only. |
| 10 | Why? | Info icon. Click → side panel slides out (Section 6). |

Column visibility, order, width, and sort are persisted in `settings.grid_layout` per user.

### 4.3 Inline editing

Single click on a cell in the Category or Cost-center column opens an inline dropdown. The dropdown is searchable, keyboard-navigable, and shows the current value highlighted. ENTER commits; ESC cancels. Commits go through the same backend path as the manual-override panel in Section 6 — so they generate `transaction_events` rows, update the learned vendor map, and bump `*_source = 'manual_user'`, `*_confidence = 1.0`, green flag on the edited axis.

### 4.4 Multi-row bulk edits with optional rule write-back

Shift-click rows, or filter the grid and CTRL/CMD-A to select everything visible. A floating toolbar appears with:

- **Target axis selectors** — Category dropdown, Cost-center dropdown. Either or both may be set.
- **Apply** button — applies the chosen value(s) to all N selected rows.
- **"Also save as a rule" checkbox** — coupled to the apply. When ticked, the system inspects the selection and auto-proposes a one-off rule:
  - Match pattern: longest common merchant substring.
  - Account constraint: if all selected rows share one account, set to that account; else leave unconstrained.
  - Amount range: min/max of selected amounts, rounded outward.
  - Location: if all selected rows share a city/state, include them.
  - The proposed rule is shown in a confirmation toast with the apply count and an "Edit this rule" link before it goes live. The user can dismiss the toast to apply-without-saving-rule.
- If the selection is too heterogeneous to infer a clean pattern (no shared merchant substring at all), the "save as rule" checkbox is greyed out with a tooltip; bulk apply still works.

### 4.5 Filters

Per-column filter row, always visible just below the headers. Filter values persist in URL query parameters so a filtered view is shareable / bookmarkable. The Flag-column filter has three convenience presets pinned at the top of its dropdown: "Show red only," "Show yellow & red," "Show green only."

**Default view on grid open is "Show yellow & red"** — the operator's daily queue. They opt into seeing green rows.

### 4.6 Group-by

Drag any column header into the group-by bar above the grid. Grouping by Category → expand-collapse with subtotals per group. Grouping by Cost center → per-entity rollups. Grouping by Account + Month → reconciliation-flavored view that Phase 2's reconciliation UI will lean on. Subtotals show summed amount and row count.

### 4.7 Keyboard

- Arrow keys move the focused row.
- ENTER on a Category or Cost-center cell opens its dropdown.
- ESC closes any open editor or the side panel.
- CTRL/CMD-A selects all currently visible (filtered) rows.
- CTRL/CMD-C copies selected cell range to the system clipboard (Excel-pasteable).
- Spacebar toggles row selection.

### 4.8 Layout

```
┌──────────────────────────────────────────────────────────────┐
│ Top nav: Logo | Transactions | Rules | Dashboards | Settings │
├──────────────────────────────────────────────────────────────┤
│ Flag dock: 3 red · 7 yellow                          [▾]     │  ← Section 7
├──────────────────────────────────────────────────────────────┤
│ Group-by bar: [drag column headers here]                     │
├──────────────────────────────────────────────────────────────┤
│ Filter row + column headers                                  │
├──────────────────────────────────────────────────────────────┤
│ Grid rows (virtualized)                          │ "Why?"    │
│   ☐ 🟡 2026-04-12 Chase…1234 Whole Foods … -82  │  side     │
│   ☐ 🔴 2026-04-12 Amex…5678  Unknown Vendor  -20│  panel    │
│   ☑ 🟢 2026-04-11 Chase…1234 Costco        -312 │  (slides  │
│   ...                                            │   in)     │
├──────────────────────────────────────────────────────────────┤
│ Bulk-edit toolbar (appears when ≥2 rows selected)            │
│  Category: [▾]  Cost center: [▾]  ☐ Save as rule  [Apply]    │
└──────────────────────────────────────────────────────────────┘
```

The side panel is hidden until a row is clicked (or "Why?" icon clicked); width is ~40% of viewport, dismissable.

### 4.9 Performance

AG Grid virtualization handles 50k+ rows with no special tuning. The backend list endpoint paginates the result set (default 500 rows per page, infinite-scroll) and accepts the active filter set as URL params. Filters and group-bys are server-side when row count > 5,000 to avoid pulling everything into the browser.

---

## 5. Rules & Recurring-Expectations management UI

A secondary surface reached from the top nav. The operator visits it deliberately — to add a rule, audit one, or look at an entity's recurring bills. The grid is where they spend their day; this is where they spend ten minutes a week.

### 5.1 Layout

A two-pane workspace:

- **Left pane** — toggleable between two views:
  - **Flat view** (default): sortable/filterable table of every rule and every recurring expectation in the system. Columns: name, kind (`rule` / `recurring` / `geography`), cost center, category, vendor pattern, last matched, match count (30d), active. Filters: cost center, kind, category, "has matched in last 30d", active. Row-click opens the rule in the right pane.
  - **Per-entity view**: a left-side scroll list of cost centers. Clicking one swaps the right pane to the **entity dashboard** (Section 5.4), which contains its rules and recurring expectations inline.
- **Right pane** — the editor for the selected rule/expectation, OR the entity dashboard if a cost center is selected from the per-entity list.

### 5.2 Rule editor — "Create rule" picker plus three kind-specific forms

Three rule kinds in a single shared form would confuse a non-technical operator (frequency fields they'll never use; vendor patterns that don't apply to geography rules; conditional show/hide making the form feel unstable). The UI instead uses a two-step pattern:

**Step 1 — "Create rule" picker.** When the operator clicks "+ New rule" in the flat view (§5.1), they see three labeled cards side by side:

| Card | Purpose |
|---|---|
| **"Recurring bill"** | A regular charge that should appear on a schedule. Auto-tags matching transactions and red-flags the entity's running tally when expected charges go missing. |
| **"One-off rule"** | A fixed pattern that should always tag a certain way (e.g. "Home Depot over $200 on Mom's card → Building 1 Repairs"). |
| **"Location-based rule"** | Attribute a transaction by where it happened (e.g. "Anything in NYC → Curtis," "Anything in NYC tagged Travel → Joint"). |

Each card has a one-sentence description and an example. Clicking a card opens the kind-specific form in the right pane.

**Step 2 — Kind-specific form.** Each form shows only the fields that matter for that kind. The underlying data model is unchanged — `categorization_objects` with a `kind` discriminator — this is purely UI layering.

#### 5.2.A Recurring-bill form (`kind = recurring_expectation`)

- Name (required, human-readable)
- Cost center (required — dropdown of active cost centers, with sentinels excluded)
- Category (required — dropdown of canonical categories; "request new category" opens a sub-form that proposes, doesn't activate)
- Personal/business badge (read-only, derived from cost center kind)
- Vendor matching:
  - Mode: `substring`, `regex`, or `exact` (radio)
  - Pattern (text, with "test against the last 50 transactions" preview)
- Amount range (optional): min / max in dollars (persisted as signed cents)
- Account constraint (optional, multi-select)
- Expected frequency: `monthly` | `quarterly` | `annual` | `custom` (Phase 2)
- Expected day-of-period: integer (e.g. "around day 5")
- Tolerance window: ± N days (default 7)
- Expected card (optional — the card it usually lands on; mismatch yellow-flags, never blocks the match)
- Typical amount: midpoint with a ± tolerance band (yellow-flag if outside this band but inside the hard min/max)
- Notes (free text)
- Active toggle

#### 5.2.B One-off-rule form (`kind = one_off_rule`)

- Name (required)
- Cost center (required)
- Category (required)
- Personal/business badge (read-only)
- Vendor matching:
  - Mode: `substring`, `regex`, or `exact` (radio)
  - Pattern (text, with "test against the last 50 transactions" preview)
- Amount range (optional)
- Account constraint (optional, multi-select)
- **Optional location match** (collapsed by default; expand to add):
  - `match_city`, `match_city_variants`, `match_state` — same semantics as §3.3
- **Optional category match** (only fires once the category cascade has resolved to this category — lets a rule narrow to "only when this turns out to be Travel")
- Notes
- Active toggle
- Priority (integer, defaulted from "how many match conditions are set"; the user can override)

#### 5.2.C Location-based-rule form (`kind = geography_rule`)

- Name (required)
- Cost center (required)
- Personal/business badge (read-only)
- **Location match** (required — at least one of city or state must be set):
  - `match_city` (canonical name, text)
  - `match_city_variants` (one-per-line; case-insensitive; auto-pre-filled from the cost-center's home-location list when the operator picks the cost center, then editable)
  - `match_state` (2-letter code; full state name accepted and normalized on save)
- **Optional category match** (the NYC+Travel example lives here)
- No vendor matching, no amount range, no account constraint — by design. Location rules attribute *all* charges in a place, not a specific kind of charge from a specific merchant.
- Notes
- Active toggle
- Priority (integer, defaulted from "how many match conditions are set"; the user can override)

Worked example — the NYC+Travel rule, expressed in form 5.2.C:
- Name: "NYC Travel → Joint (parents visiting)"
- Cost center: Joint
- Location match: city = "New York", variants = `NYC / Brooklyn / Queens / Manhattan / Bronx`, state = `NY`
- Category match: Travel
- Priority: 2 (auto-set; overrides the simpler default `(NYC) → Curtis` at priority 1)

### 5.3 Creating a rule from a confirmation

Two pathways:

- **From the grid's bulk-edit toolbar** (Section 4.4): tick "Also save as a rule" when applying a bulk correction. The system auto-proposes the rule from the selection; the user can edit or accept.
- **From the side-panel override** (Section 6): when the operator overrides a single transaction's tag, the side panel shows a "save as rule?" affordance:
  - **Just override** — updates the learned vendor map silently, no rule created.
  - **Save as one-off rule** — opens this editor pre-filled with the transaction's merchant/amount/account/location, defaulting to a `substring` match on the merchant.
  - **Save as recurring expectation** — same as above but `kind = 'recurring_expectation'`, frequency dropdown defaults to `monthly`, expected day-of-period defaults to the transaction's day, typical amount defaults to the transaction's amount.

Rule creation is always an explicit click; auto-learn only writes to the learned vendor map.

### 5.4 Entity dashboard (right pane when an entity is selected)

Structure, top to bottom:
- Header: entity name, kind badge, running tally (signed dollars), last activity date, edit-entity button.
- For business entities: the running negative tally with a small sparkline of cumulative spend over the last 90 days. A red banner appears if the tally is "significantly out of expected range" (Phase 2 — threshold configurable per entity).
- For personal entities: total spend, with a stacked-bar by category for the last 30/90/365 days (Phase 1).
- **Recurring expectations** card: list of every recurring expectation attached to this entity. Each row shows: name, expected date window, last matched date, status (`on-track` / `due soon` / `overdue` — overdue is the trigger for a red flag, see Section 7). Inline "add new" button.
- **One-off rules** card: same layout, no schedule columns.
- **Geography rules** card: same layout, location condition shown in place of vendor pattern.
- **Recent transactions** card: 30-day list of all transactions tagged to this entity, with flag color shown. Each row links to the grid pre-filtered to that transaction (rather than to a separate page).
- **Notes** card: free text the user maintains (e.g. "Building 1 is the SF property, manager: Jane").

A non-technical user should be able to: see the building's running tally, scroll the recurring bills they expect, notice one didn't appear (red row), click into it, and decide whether to extend the tolerance window or wait.

---

## 6. Per-transaction "why?" view — as a grid side panel

Not a standalone page. A right-side slide-out from the grid (Section 4.8). Opens when the operator clicks a row or the row's "Why?" icon; closes with ESC, the panel's close button, or clicking another row (which updates it in place).

Layout, top to bottom:
- Header: date, merchant, amount (with sign), account, current category, current cost center, the two flag colors as separate pills.
- **Reasoning** panel, two columns side by side — one for the category axis, one for the entity axis. Each column shows:
  - Source layer (Recurring Expectation, One-off Rule, Learned Vendor Map, Geography Rule, Card Default, Claude API, Manual, Sentinel)
  - For rule/expectation sources: clickable link to the rule (jumps to Section 5's editor), the version that matched, and the relevant snippet ("matched substring 'PG&E' in description")
  - For Claude API source: the scrubbed payload that was sent (collapsible), the model's response, and a "request again" button (which re-asks the API; useful after the user has cleaned up the merchant text)
  - For learned/heuristic/card-default: the lookup row or location string used
  - For sentinel: an explanation of why nothing matched ("no rule matched, location did not parse, learned-map confidence below threshold")
  - Confidence number
- **Override** panel: two dropdowns (category, cost center) and a "save" button. Saving sets both `*_source = 'manual_user'` and both `*_confidence = 1.0`, and offers the rule-creation prompt from Section 5.3.
- **History** panel: every state this transaction has been in, who/what changed it, when. Backed by the `transaction_events` audit table.

Because the panel sits next to the grid, the operator can correct one row, see the panel update, click the next yellow row, and never lose grid context.

**As built (slice 1A.7, `TransactionPanel.tsx`).** Opens from a dedicated ⓘ column (not whole-row click, which would collide with single-click cell editing); closes on ESC / ✕. Shipped: the two-axis reasoning (source label, ref name, confidence, explanation), the override panel (reuses `PATCH /api/transactions/{id}`, which also teaches the learned map), a **"Confirm as correct"** action (stamps the current non-sentinel inferred tags manual/green in one click), a **"Save as a rule"** action (one-off rule from this row's merchant + tags, applied immediately), and the history panel from `transaction_events`. Deferred to later slices: clickable jump-to-rule links, the Claude-API payload/response view + "request again" (1A.9), and the geography/location reasoning string (1A.8).

---

## 7. Flag dock

A persistent strip below the top nav, above the grid's group-by bar (Section 4.8). Always visible.

### 7.1 What populates it

Three kinds of entries, surfaced in priority order (red first, then yellow):

- **Transaction-level**: any transaction whose `flag_color_effective` is yellow or red. Grouped by entity, collapsible.
- **Recurring-expectation-level**: any recurring expectation whose expected window has elapsed without a matching transaction. Red.
- **Entity-level** (Phase 2): any business cost center whose running tally is outside its expected range by more than the configured threshold. Red.

### 7.2 Visual layout

- A compact strip showing summary counts: e.g. "3 red · 7 yellow". Click expands a dropdown panel below.
- Inside the dropdown, entries are grouped by source kind (transaction / recurring / entity) and within each group by entity. Each entry shows one line: icon + short label + entity tag.
- Each entry is a link; clicking does **not** navigate away from the grid — it sets the grid filter and scrolls to the relevant rows. For example:
  - Transaction entries → filter grid to that one transaction's ID and open the "why?" side panel (Section 6)
  - Recurring-expectation entries → navigate to the recurring expectation in the rules editor (Section 5) with its "last expected window" highlighted
  - Entity entries → navigate to the entity dashboard (Section 5.4)
- A "snooze until …" affordance per entry (date picker) — snoozed entries hide from the dock but still exist; expiry returns them.

### 7.3 Refresh

The dock query reruns after every ingest, every rule edit, and on a 60-second client-side timer. No websockets — single-user local app doesn't need them.

---

## 8. Historical Excel import (dev/training tool)

This is **not** part of the shipped operator experience. It is a dev-side tool that the trainer uses on Mac to convert thousands of historical Excel transactions into a populated seed database that ships with the installer. The operator on Windows never sees this wizard.

Produces three artefacts that go into the shipped seed DB: canonical category list, seed rules in the learned vendor map, and historical transactions in the same `transactions` table marked `source = 'excel_historical'`.

### 8.1 Wizard flow

1. **Upload**: drag-and-drop the consolidated workbook. The system reads sheet names and shows a per-sheet table: detected row count, header row preview, "what is this?" dropdown with options:
   - "All-cards consolidated sheet" → import as transactions, sheet header maps the columns
   - "Single-card sheet — pick the card" → import as transactions for that account
   - "Costco item list" → import as annotations (Section 2.4); flagged items become business annotations attached to the parent Costco transaction by date+amount match (best effort; unmatched rows go into a "could not link" review pane)
   - "Amazon item list" → same as Costco
   - "Skip"
2. **Column mapping per sheet**: the same column-mapping UI used in the live CSV import. Required mappings: date, amount, description, (optional) merchant, (optional) location.
3. **Categorization pass**: the system runs the cascade over all imported rows. Most will hit sentinels because no rules exist yet — that's expected. The result is a row-by-row review table.
4. **Canonical category derivation**: the system reads the user's historical category column (mapped in step 2 from whatever column held "Category" in the Excel) and shows a deduplicated list with raw spelling variants grouped (e.g. "Groc", "Groceries", "Grocery" suggested to merge). The trainer reviews and approves the canonical list. Only approved categories become live; everything else remains as `is_active = false` until promoted.
5. **Seed rule generation**: for every (merchant, category) pair that occurs ≥ N times in the historical data (default N = 3, tunable in the wizard), the system writes a row to the learned vendor map with confidence proportional to occurrence count. The trainer can review the top-50 proposals and approve/reject in bulk.
6. **Save**: historical rows are written with `source = 'excel_historical'` and their categorizer source set to `'historical_seed'`. They participate in trend dashboards. They do **not** participate in current running tallies — see Section 8.2.

### 8.2 Historical vs current cutoff

A `settings.reconciliation_start_date` is set during dev-side training. Transactions before that date are visible in trend dashboards but excluded from per-entity running tallies (those tallies represent "money currently owed / settled for the reconciliation era"). This cleanly separates "we already lived with that" from "we are still reconciling this."

### 8.3 Year-to-year variation

Year-to-year sheet variation is expected. The wizard treats each sheet independently — its column mapping is per-sheet, not per-workbook. If next year's workbook has a different layout, the trainer re-maps that sheet only.

### 8.4 Sealing the seed DB

After steps 1–6 complete, the trainer exports the resulting DB to the repo's canonical build-input location: **`build/seed.db`** (still encrypted under the dev passphrase, gitignored). This artefact is bundled verbatim into the Windows installer per Section 13. The operator's first launch re-encrypts it under their own passphrase.

The export step is also responsible for *slimming* the trainer's working DB into the shippable seed: it strips historical transactions, transaction_events, source_files, and annotations — keeping only categories, rules, recurring expectations, geography rules, the learned vendor map, the seeded cost centers (sentinels + people + buildings), the canonical settings rows, and the secrets store (with the operator's API key). From Phase 3 it also strips bank-feed connections and their access tokens (they belong to whoever logged in to the bank); provider *app* credentials may stay, like the API key (decision 2026-10-05 D13). The trainer's working DB at `~/Library/Application Support/FamilyOfficeRecon/db.sqlite` is untouched; the slim copy goes to `build/seed.db`.

---

## 9. Phase 1 build plan

Phase 1 splits into two sub-phases:

- **Phase 1A — Working app on Mac.** The trainer's daily-use loop is fully functional locally: ingest, grid, rules, learned map, geography, Claude API, dashboards. No packaging, no Tauri, no Windows yet. Lived in for several weeks on real CSV data before any packaging work begins. This validates categorization correctness on real data before the distribution variable is introduced.
- **Phase 1B — Distribution & handoff.** Historical Excel import (the slimmed Phase 1B scope, per §2.4 and slice 1B.1), Tauri + sidecar + Windows MSI, smoke tests, handoff dry-run.

Each slice is testable in roughly one session. Steps are sequential unless noted.

### 9A. Phase 1A — Working app on Mac

**Slice 1A.1 — Repo skeleton + encrypted DB**
- FastAPI app scaffolding, React app scaffolding (Vite), one shared dev script.
- SQLite + SQLCipher integration; passphrase prompt at app launch.
- Single migration runner; initial empty schema.
- DoD: `make dev` boots both servers, prompts for passphrase, opens an empty DB.

**Slice 1A.2 — Core tables + sentinels + setup wizard + starter categories**
- Migrations for `cost_centers`, `accounts`, `categories`, `source_files`, `transactions`, `transaction_events`, `csv_column_mappings`, `geography_rules`, `settings`.
- Seed sentinels (`Unassigned-Personal`, `Unassigned-Business`, `Needs-Review`, `Uncategorized`).
- **Starter canonical category list**, seeded as `is_active = true`: `Groceries`, `Utilities`, `Dining`, `Travel`, `Repairs`, `Gas`, `Entertainment`, `Healthcare`, `Shopping`, `Other`. Lets the operator categorize from day one without waiting on slice 1B.1's historical-Excel-derived list.
- **Categories CRUD UI** (canonical list management — add / rename / activate / deactivate). Pulled forward from Slice 1A.5 so the inline-editable Category column in 1A.4's grid has real categories to choose from.
- Setup wizard: family members (defaults Francis/Peggy/Curtis/Jarett/Joint), buildings, `reconciliation_start_date`. The wizard also displays the starter category list and lets the trainer edit it before live use.
- DoD: tables exist, sentinels seeded, starter category list visible and editable, setup wizard completes and writes rows.

**Slice 1A.3 — Account management + CSV upload + column mapping + first adapter**
- UI to add credit cards (name, bank, last4, optional default cost center).
- Drag-and-drop CSV upload; on first upload of a new header signature, show column-mapping UI; persist mapping in `csv_column_mappings`; subsequent same-signature uploads auto-apply.
- One-bank ingestion adapter (Chase recommended).
- Sign-convention unit test for that adapter.
- Sentinel-only categorizer behind the ingest — every fresh row lands in `Uncategorized` + `Unassigned-Personal` with red flags, `categorizer_source = 'sentinel'`.
- **Import result toast** (per Section 2 dedupe-visibility): every CSV upload produces an explicit summary toast: "Imported X new rows; Y rows skipped as duplicates." When Y > 0, the toast includes a "View skipped" link that opens a panel listing the skipped rows with per-row "Force-import as new" buttons.
- DoD: upload a real Chase CSV, see normalized rows in the DB with correct signs, all sentinel-tagged; see the import result toast with accurate counts; re-upload the same CSV, see "Imported 0 new rows; N rows skipped" and confirm the "View skipped" panel lists every row of the file.

**Slice 1A.4 — The transactions grid (MVP)**
- AG Grid Community wired up with all columns from Section 4.2.
- Inline editing on Category and Cost-center columns (Section 4.3) — single click opens dropdown, ENTER commits via manual-override backend path. (Category dropdown is populated from the starter list seeded in slice 1A.2.)
- Multi-row selection + bulk-apply toolbar (Section 4.4) **without** the "save as rule" coupling yet.
- Per-column filters (Section 4.5) with the default "yellow & red only" view.
- Backend list endpoint with filter params, server-side pagination above 5k rows.
- Dedupe key enforcement, "force-import as new" override in upload UI (slice 1A.3 introduced the toast UX; this slice persists the "View skipped" panel as a navigable history surfaced from the grid's import-history view).
- Flag dock skeleton (transaction-level entries only — recurring/entity come later).
- DoD: upload a CSV, see all sentinel-flagged rows in the grid; bulk-select a group and apply a category; correct one row inline; re-upload the same CSV and see the result toast "Imported 0 new rows; N rows skipped as duplicates" with the View-skipped panel listing every row.

**Slice 1A.5 — Rules UI flat view + kind-specific editors + cascade layers 1–2**
- `categorization_objects` table (unified `rules` + `recurring_expectations` + `geography_rules` with a `kind` discriminator).
- Flat view from Section 5.1.
- **"Create rule" picker** with three labeled cards ("Recurring bill," "One-off rule," "Location-based rule") — see Section 5.2. Each card opens a kind-specific form with only the fields relevant to it. No combined multi-kind form.
- Cascade layers 1 (recurring expectations) and 2 (one-off rules) for both axes (Section 3.1, 3.2).
- Multi-match precedence (Section 3.5).
- Categories CRUD is **not** part of this slice — already shipped in slice 1A.2.
- DoD: from the "Create rule" picker, create one recurring expectation and one one-off rule; re-categorize all sentinel-tagged transactions and see matches turn green in the grid.

**Slice 1A.6 — Account & import management + coverage timeline** *(inserted 2026-06-09; bumped the following slices by one — see decision log)*
- `DELETE /api/imports/{id}` — cascade-delete a source file's transactions (+ their audit events) and the source-file record; frees the dedupe slots so a corrected file re-imports cleanly. Explicit confirm warns that manual edits on those rows are lost, and that overlap rows attributed to a deleted file can be restored by re-importing the overlapping file.
- `GET /api/imports/coverage` — per credit-card account, the **merged coverage spans and the gaps between them**, plus a global min/max date for a shared axis. Coverage is the union of the account's `source_files` spans (what you uploaded), not transaction presence.
- Accounts tab gains, per card: its **imports list** (filename · coverage · rows · uploaded) each with a **Delete** button (confirm → cascade), and a **coverage timeline** — a lightweight track on a shared date axis with covered ranges as solid bars and **gaps rendered as a distinct, visible break** (missing range labeled on hover).
- This is a down payment on Phase 2: the coverage spans/gaps are exactly the reconciliation-window gating data, surfaced early.
- DoD: delete an import → its rows vanish from the grid; each card shows a coverage track with a clearly visible gap where a month is missing; re-importing a previously-deleted file succeeds.

**Slice 1A.7 — Learned vendor map + side-panel "why?" view + grid's "save as rule" coupling**
- `learned_vendor_map` table.
- Category-cascade layer 3.
- Per-transaction "why?" side panel from Section 6, wired to grid row clicks.
- Confirmations via the side panel update the learned map and optionally create a rule (Section 5.3).
- Grid's bulk-apply toolbar gains the "Also save as a rule" checkbox + pattern-detection logic (Section 4.4).
- DoD: confirm a handful of transactions from the side panel, see the next ingest auto-categorize them; bulk-correct 10 rows and watch the toolbar offer a one-off rule that captures the shared merchant.

**Slice 1A.8 — Geography rules + card defaults + location parsing (with variants)**
- **Location parsing utility** (Section 3.3.1). Extracts `(parsed_city, parsed_state)` from `description_raw` for major US patterns and **normalizes state to a canonical 2-letter code** (`NY ↔ New York` happens once, here, never in each rule).
- `geography_rules` table populated by setup wizard with one default per person. The wizard prompts for each person's home city/state **and a list of accepted variants** — e.g. "Curtis lives in: New York, NY (also accept: NYC, Brooklyn, Queens, Manhattan, Bronx)". Variants are persisted on the rule (`match_city_variants`).
- Setup wizard adds a "any category-specific overrides?" follow-up step (e.g. seed `(NYC + variants, NY) + Travel → Joint`).
- Entity-cascade layer 3 (geography). *(Layer 4, card default, was pulled forward into slice 1A.7 — see decision log 2026-06-09; it's independent of location parsing.)*
- Match logic: parsed_state equals `match_state` AND lowercase(parsed_city) is in the lowercase set of `[match_city] ∪ match_city_variants`.
- DoD: ingest a transaction with `description_raw` containing "BROOKLYN NY" and confirm it resolves to Curtis via the variant match; ingest one with "NEW YORK NY" and confirm the same; ingest a Travel-categorized charge in any NYC variant on a shared card and confirm it resolves to Joint via the override rule.

**Slice 1A.9 — Claude API fallback (both cascades)**
- Scrubbing utility per Section 12.
- Encrypted secrets store for the Anthropic API key.
- Settings UI to enter / rotate the key.
- Category-cascade layer 4 + entity-cascade layer 5 (Claude API).
- New-category proposals stored `is_active = false` until approved.
- DoD: a vendor in an unknown city on a card with no default goes to the API and comes back with a category + personal/business decision; the operator can approve or override from the side panel.

**Slice 1A.10 — Flag dock fully populated + snooze + re-categorize-on-rule-edit queue**
- Flag dock adds recurring-expectation entries (overdue detection).
- Snooze affordance per entry.
- Re-categorize-on-rule-edit review queue (Section 3.6) wired into the dock as a "stale categorization" group.
- "Test against last 50 transactions" preview in the rule editor.
- DoD: edit a rule; see affected past transactions appear in the stale queue; bulk-apply the new categorization from the dock.

**Slice 1A.11 — Per-entity dashboards**
- Per-entity dashboard view (Section 5.4) for both personal and business kinds.
- Personal entity stacked-bar by category, last 30/90/365 days.
- Business entity running negative tally + 90-day cumulative sparkline.
- DoD: open a business dashboard, see the running tally match the signed sum of charges since `reconciliation_start_date`; open a personal dashboard, see stacked-bar match manual math on a small sample.

**End of Phase 1A.** Before any Phase 1B slice begins, the trainer lives in the app on Mac for several weeks on real CSV data. This is the validation step for categorization correctness; the distribution variable is not introduced until 1A's behavior is trusted.

### 9B. Phase 1B — Distribution & handoff

**Slice 1B.1 — Historical Excel import (dev/training tool) — slim scope**
- Section 8 wizard, dev-only (no need to ship in installer).
- Per-sheet import of historical transactions into `transactions` with `source = 'excel_historical'`.
- Canonical category derivation: dedupe the historical-data category column, surface raw variants for trainer review, propose merges, write approved categories with `is_active = true`. (Starter categories from slice 1A.2 already exist; this step proposes *additions*, not the whole list.)
- Seed rule generation: for every (merchant, category) pair occurring ≥ N times in the historical data, write a row to the learned vendor map with confidence proportional to occurrence count. Trainer reviews top-50 proposals and approves/rejects in bulk.
- "Export as seed.db" action: writes the slimmed seed DB (see Section 8.4) to **`build/seed.db`** at the repo root, gitignored, treated as the canonical build input for slice 1B.2.
- **Out of scope for this slice**: Costco/Amazon item-list linking, `transaction_annotations`. Per §2.4, item-level review is deferred entirely from Phase 1 and re-enters scope only when transaction splits become a first-class concept (post-Phase 2).
- DoD: trainer uploads the consolidated workbook, walks the wizard, ends with the additional categories merged into the canonical list, a populated learned vendor map, and historical transactions visible in trend dashboards. The exported `build/seed.db` opens cleanly with the dev passphrase and contains *only* the slimmed contents listed in Section 8.4 (no historical transactions, no annotations).

**Slice 1B.2 — Distribution: Tauri shell + sidecar + Windows installer**
- Tauri shell wrapping the React frontend.
- Python/FastAPI backend bundled as a sidecar (PyInstaller-built executable next to the Tauri binary).
- Windows MSI installer (Wix toolchain) bundles `build/seed.db` + `seed_rules_pack.json` from slice 1B.1.
- **Scripted MSI build command** (`make installer` / `npm run installer`): runs only Track A from Section 13.7 — React build, PyInstaller, Tauri compile, Wix wrap. **Does not** invoke the historical Excel wizard or anything from slice 1B.1. Reads `build/seed.db` as a pre-existing artefact.
- **Fail-fast on missing seed**: the build script checks for `build/seed.db` before doing any work. If absent, it exits with a clear message ("No build/seed.db found. Run the Historical Excel wizard and export, or copy a previously-exported seed into place. See Section 13.7.").
- First-launch flow: detect no DB → copy `seed.db` → prompt for new passphrase → atomic `PRAGMA rekey` → continue.
- API key pre-population: trainer embeds the operator's Anthropic key into `seed.db` (encrypted under dev passphrase) before sealing; re-encryption preserves it.
- **Dev "Reset to seed" affordance**: a debug-only Settings action (visible only when `NODE_ENV !== 'production'`) that closes the DB, deletes the active app-data DB file, copies `build/seed.db` into its place, and restarts the first-launch flow. Lets the trainer rehearse the operator's first-launch experience on Mac without manually wiping `~/Library/Application Support/FamilyOfficeRecon/`.
- DoD: (a) `make installer` produces an MSI from existing `build/seed.db` in under 5 minutes without re-running the wizard; (b) deleting `build/seed.db` and running `make installer` fails immediately with the documented error; (c) installing the MSI on a Windows VM, first launch prompts for passphrase and opens with all training data present, ready to ingest a fresh CSV; (d) "Reset to seed" on Mac reproduces the same first-launch experience locally.

**Slice 1B.3 — Smoke tests on Windows + polish + handoff dry-run**
- Walk the full daily loop on Windows (upload CSV, grid renders, inline edit works, bulk apply works, side panel works, rules UI works).
- Verify the first-launch passphrase rotation.
- Verify dashboards.
- Empty states, error toasts, accessibility pass (keyboard navigation across the grid).
- Document the operator handoff process (one-page README).
- DoD: a complete dry-run of the operator's first month — install, set passphrase, upload 4 weekly CSVs, correct yellow/red rows, build up the learned map — works without trainer intervention.

---

## 10. Phase 2 build plan

Sketched at coarser granularity — fine slicing happens at the start of Phase 2.

- **2.1** Central account ingestion adapter; populate `accounts` with the one `kind = 'central'` row; deposits land as positive-amount transactions.
- **2.2** Deposit-to-entity attribution: parse description text for entity `slug`/`name` matches; categorize as `'Reimbursement'` category; cost center = the matched building. Unmatched deposits go to `Needs-Review`.
- **2.3** Reconciliation window object (`reconciliation_runs` table): id, window_start, window_end, lag_buffer_days, created_at, completed_at, status.
- **2.4** CSV-coverage gating: check all active accounts have `source_files` covering the window + lag buffer; block the reconcile action with a specific "missing X for account Y" message if not.
- **2.5** Per-entity period reconciliation: sum charges, sum reimbursements, compute outstanding; persist results in a `reconciliation_entity_results` table keyed by `(reconciliation_run_id, cost_center_id)`.
- **2.6** Lump-sum allocation UI: when one deposit settles multiple periods, the operator maps it to outstanding balances; system suggests the oldest first.
- **2.7** Carry-forward handling: outstanding balances roll forward to the next run unless explicitly written off.
- **2.8** Reconciliation report view: per-entity status, drill-down to settling deposits and settled charges.
- **2.9** Entity-level red-flag rule for running tally out of expected range; the threshold is per-entity, configurable in the entity dashboard.
- **2.10** *(added 2026-10-07)* Non-reimbursement activity on the central account. Its statement is the account's full activity (card payments, transfers, brokerage moves, interest, the odd personal payment), not just reimbursements. Categories carry `exclude_from_totals` (migration 0019; starter **Transfer** and **Interest**), and rows in such a category count in no total: person spend, building tally, reconciliation runs and drill-downs. Rules **scoped to the central account** run first in its classifier (at import and on "Re-run rules", which now re-runs central rows through the central classifier, skipping split portions and hand-set axes); unscoped rules never apply there. The Reconcile tab gains **Not a reimbursement…** on the deposits queue and a **Money out to review** queue (`GET /api/reconciliation/unreviewed-outgoing`), both tagging through the manual override with an optional account-scoped rule.

---

## 11. Phase 3 — automatic bank feeds

Revised by the 2026-10-05 Phase 3 plan audit (decision log, D1–D13). Phase 3 replaces manual CSV download with an automatic feed from a bank-data provider, without changing downstream logic (categorizer, reconciliation, dashboards). **It starts only after the Phase 1B handoff**, once the operator has run v1 through at least one full monthly reconciliation on real data (D1).

**Provider (D2).** Teller is primary; SimpleFIN Bridge is the documented fallback; Plaid is rejected for this app. New schema and code use provider-neutral `feed_*` names so a fallback is a new adapter, not a redesign. Pricing and coverage of the family's actual banks are re-verified at kickoff (slice 3.0).

**What crosses the network (D3).** Inbound only. The app sends the provider its own app credentials, per-connection access tokens, and provider account ids — never transaction data, names, tags, or Claude output. Bank logins happen inside the provider's connect widget; the app never sees or stores bank passwords. See §12 and the house rules' Security section.

**Ingest seam (D8).** Not a `TransactionSource` class hierarchy (the earlier sketch). `run_ingest` already takes injected `classify` / `source` / `post_classify`; its post-parse half (classify → dedupe → insert → `source_files`) is extracted into one shared `ingest_normalized_rows(...)`. The CSV path is *parse + map → rows → shared function*; the feed path is *provider adapter → rows → shared function*. Both share normalize / location / merchant / cascade / dedupe, so they can't drift.

**Central-account rows (D9).** `transactions.source` is provenance only. Central behaviour — deposit-split eligibility, "Re-run rules" using the central classifier (2.10), the unmatched-deposit and money-out queues, deposit-map teaching — keys on `accounts.kind == 'central'` (today it checks `source == 'csv_central'` in five places, which feed rows would bypass). Switched in slice 3.1.

**Accounts and linking (D4, D11).** An account row exists per card regardless of how its data arrives. A provider account is linked to an existing account **explicitly** by the operator (suggested by last4, never auto-linked; one-to-one). Additive migration: `accounts.feed_provider`, `accounts.feed_account_id`, `accounts.feed_start_date` (the cutover), and a `feed_connections` table (provider, status incl. `needs_reauth`, last successful sync).

**Dedupe and cutover (D4).** See §2 "Dedupe across sources": provider-id key for feed rows, a per-account cutover date (suggested = the day after the account's last CSV `coverage_end`), and a probable-duplicate check on CSV rows after the cutover.

**Posted only (D5).** Pending transactions are ignored until they post. Each sync re-fetches an overlap window (last `coverage_end` − 10 days) to catch late posts; provider-id dedupe makes the overlap safe.

**Signs (D6).** One adapter per provider, with sign-convention tests built from **recorded real responses**, per account type (card and depository/central). Nothing is assumed from provider docs.

**Coverage (D7).** Each successful sync writes a `source_files` row with `coverage_end` = sync date − a settle margin (default 3 days, editable in Settings). An empty successful sync still records coverage; a failed sync records nothing. `reconcile.coverage_gaps()` and the coverage timeline are unchanged.

**Sync trigger and reconnect (D10).** A "Sync now" button plus auto-sync on unlock when the last sync is older than 24h (setting). No background scheduler and no webhooks — local-first means no public endpoint. A connection needing re-login, or a linked account with no good sync in N days (default 7), raises a **red** flag-dock entry.

**Secrets and handoff (D13).** Provider app credentials and access tokens live in the encrypted `secrets` table. The seed export strips connections and access tokens; provider app credentials may be pre-populated like the Anthropic key. Disconnect revokes the token and keeps imported rows; the account falls back to CSV, still protected by the cutover + probable-duplicate check.

**Slices.**
- **3.0 Kickoff spike (no app code):** re-verify provider pricing and coverage for the family's banks; capture sample responses as test fixtures; confirm the connect widget runs inside the Tauri webview (fallback: system browser + localhost callback).
- **3.1 Refactor:** `ingest_normalized_rows` seam + central-by-account-kind. No behaviour change; guarded by the existing tests.
- **3.2 Provider adapter:** adapter + sign tests; migration (`feed_connections`, the three `accounts.feed_*` columns, rename `teller_category_raw` → `feed_category_raw`); secrets entries.
- **3.3 Sync engine:** posted-only, overlap re-fetch, provider-id dedupe, cutover, coverage with settle margin, CSV probable-duplicate check.
- **3.4 UI + dock:** Settings → Bank connections, linking + cutover, Sync now, auto-sync on unlock, needs-reauth / stale red dock entries, Accounts-tab 🔗 badge, seed-export strip.
- **3.5 Category-layer review:** decide §11.1 from the data.

### 11.1 Provider category as a *candidate* cascade layer (deferred)

Bank-feed providers deliver their own category guess per transaction. Throwing it away would waste a signal; trusting it blindly would couple the user-facing categorization to a third-party taxonomy we don't control. **Decision 2026-10-05 (D12): deferred.**

- **Stored from day one.** The raw string goes in `feed_category_raw` (diagnostic only; the operator never sees it as the active category).
- **No cascade layer in the first cut.** Rules, the learned vendor map, and the Claude fallback already categorize; a mapping table + Settings UI is real work.
- **Evaluation (slice 3.5).** After about a month of feed data, measure how often a clean mapping of the provider's category would have matched the category the operator confirmed. Build the layer only if it would have saved meaningful review work.
- **If built**, the earlier design holds: the layer sits between the learned vendor map and the Claude fallback, is never authoritative (yellow-tier 0.65–0.85), and maps provider categories through a DB-stored, UI-editable lookup table. Once the operator confirms such a row, the learned vendor map captures the merchant→category pair, and future rows go green via the learned map, not the provider.

---

## 12. Security data flow (plain prose)

What lives on each machine, what goes where, and what gets scrubbed before it leaves.

**Stays on the operator's Windows machine, always:**
- The full SQLite database (`%APPDATA%\FamilyOfficeRecon\db.sqlite`, encrypted at rest with SQLCipher).
- Every raw CSV the operator uploads (`%APPDATA%\FamilyOfficeRecon\source_files\`; never transmitted).
- The secrets (the Anthropic key, and in Phase 3 the bank-feed provider's app credentials and access tokens), stored in the encrypted DB's `secrets` table (decision 2026-06-13, slice 1A.9 — not a separate file), unlocked by the same passphrase as the DB.
- Family member names, building names, account display names, last4s.
- The full transaction list including descriptions, amounts, dates, categories, cost-center tags, learned vendor map, all rules, recurring expectations, and geography rules.
- Local logs (`%LOCALAPPDATA%\FamilyOfficeRecon\logs\`).

**Stays on the trainer's Mac, always (during dev/training):**
- The historical Excel file the trainer imports during Section 8.
- A separate dev-encrypted SQLite DB used to produce `seed.db`.

**The handoff artifact (`seed.db` inside the MSI installer):**
- Contains canonical categories, all trainer-authored rules, the learned vendor map built from the historical Excel, geography rules, and pre-populated Anthropic API key.
- **Does not contain raw historical transactions, transaction descriptions, family member names other than the seeded sentinels and identities the operator already knows, or anything else that would be sensitive outside this household.** Specifically: the trainer's working DB has historical transactions (Section 8); the sealed `seed.db` strips those out, keeping only categories, rules, learned-map, geography rules, and the canonical cost-center list with sentinels. This is a deliberate slim-down step in slice 1B.1's "export" action.
- Encrypted under a known dev passphrase shipped with the installer. The installer prompts the operator to rotate the passphrase on first launch (atomic `PRAGMA rekey`), at which point the dev passphrase is no longer valid.

**Crosses the machine boundary when the Claude API is called (cascade layers 3.1.5 and 3.2.5)** — and, from Phase 3, when a bank feed syncs (below). The payload sent over the network contains, per transaction, exactly:

| field | included? |
|---|---|
| `merchant` (extracted) | yes |
| `description_raw` cleaned to remove obvious PII (card last4 patterns, names matching the family-member table, account numbers stripped via regex) | yes — see scrubbing rules below |
| `amount_cents` | yes |
| `transaction_date` | yes |
| `location_city` | yes if parsed |
| `location_state` | yes if parsed |
| `currency` | yes |
| Recent confirmed (merchant → category) pairs from the learned map, as in-context examples — merchant text and category names only | yes (helps few-shot the model) |
| Candidate category list (the canonical list, names only) | yes |
| Resolved category (only on the entity-cascade API call, which happens after the category cascade) | yes |
| Candidate cost-center list — **names suppressed; only `kind` and `slug`** if needed, and even then only for business entities (e.g. "Building-1"). Personal cost centers are never named to the API. | partial — see below |

**Personal cost-center handling.** The API is never told family-member names. When asking the API to categorize, the prompt asks for a category and a personal/business decision; the **specific personal cost-center** (which family member) is decided locally afterwards using the geography rules + card default + manual review. The API only sees that this could be "personal" or "business — Building-1/2/3".

**Scrubbing rules applied to `description_raw` before send:**
- Strip card last4 patterns (`XXXX1234`, `*1234`, `····1234`).
- Strip strings matching active family-member `name` values in the cost_centers table (case-insensitive).
- Strip strings matching active account `display_name` substrings that look like personal identifiers (best-effort regex; the cleaned text is logged locally so the operator can inspect).
- Collapse whitespace.

**Crosses the machine boundary when a bank feed syncs (Phase 3; decision 2026-10-05 D3).** The provider is an **inbound-only** source. The app sends it only its own app credentials (e.g. a client certificate), per-connection access tokens, and provider account ids, and receives transactions back. It never sends transaction data, family or building names, tags, rules, or Claude output. The operator's bank login happens inside the provider's connect widget; the app never sees or stores a bank password. **Accepted trade-off:** the provider holds read access to each linked account until it is disconnected. Access tokens never ship in `seed.db`.

**Encryption at rest.** SQLite via SQLCipher with the passphrase entered at app launch. Secrets (API keys, and Phase 3 feed credentials) live in the same encrypted DB, in the `secrets` table (slice 1A.9 — superseding the earlier "separate small encrypted file" design). The passphrase is held only in process memory; quitting the app evicts it.

**No secrets in source code.** API keys are entered via the Settings UI on first use and written to the encrypted secrets store. A documented `.env.example` lists which environment variables, if any, the dev workflow accepts (none required for production use). The Anthropic API key shipped in `seed.db` is the operator's key, pre-populated by the trainer during the seal step.

**Logging.** API request/response pairs are logged locally (encrypted DB) so the operator can audit. The on-the-wire payload itself is exactly what's listed in the table above — the log captures the same payload.

**No remote telemetry.** No usage data, error reports, or crash logs leave the operator's machine. When something breaks, they text or email the trainer and we look at their local logs together.

---

## 13. Distribution & handoff model

The two-user lifecycle — trainer on Mac, operator on Windows — needs its own architectural treatment.

### 13.1 Packaging

- **Frontend**: React (built via Vite) → static files.
- **Backend**: FastAPI + Python → packaged into a single Windows executable via PyInstaller (`pyinstaller --onefile backend.py`).
- **Shell**: Tauri (Rust) wrapping the React build. The Tauri shell launches the backend sidecar on a random localhost port, waits for the health check, then opens the React UI pointed at that port.
- **Installer**: Windows MSI via the Wix toolchain. Bundles the Tauri executable, the backend sidecar, the React static files, `seed.db`, and `seed_rules_pack.json`.
- **CI**: GitHub Actions Windows runner builds the installer. Mac is dev-only.

Why Tauri over Electron: meaningfully smaller bundle (10–20 MB vs 100+ MB), faster startup, no Chromium bundled. The sidecar pattern works the same way in both. Decision log already settled on FastAPI + Python; this preserves that.

### 13.2 On-disk locations on the operator's Windows machine

| Path | Contents | Writable? |
|---|---|---|
| `C:\Program Files\FamilyOfficeRecon\` | Executables, React build, bundled `seed.db`, `seed_rules_pack.json` | read-only after install |
| `%APPDATA%\FamilyOfficeRecon\db.sqlite` | Operator's working DB (SQLCipher-encrypted) | read/write |
| `%APPDATA%\FamilyOfficeRecon\source_files\` | Uploaded CSVs | read/write |
| `%LOCALAPPDATA%\FamilyOfficeRecon\logs\` | Local logs | read/write |

### 13.3 First-launch flow

1. Installer puts everything in `C:\Program Files\FamilyOfficeRecon\` (read-only).
2. App starts, looks for `%APPDATA%\FamilyOfficeRecon\db.sqlite`. Not found → first-run wizard.
3. Wizard greets the operator, explains what the app does at a paragraph level, then asks them to set a passphrase (with confirm). It does not accept the dev passphrase as a default.
4. App copies `seed.db` from Program Files to `%APPDATA%`, opens it under the dev passphrase, runs `PRAGMA rekey` with the new passphrase, closes and reopens to verify. (`PRAGMA rekey` re-encrypts the entire DB atomically.)
5. App marks `seed_rules_pack.json`'s version as "applied" in `settings`.
6. App is ready. All trained categories, rules, learned vendor map, and geography rules are present, encrypted under the operator's own passphrase.

### 13.4 API key handling

The operator's Anthropic API key is pre-populated by the trainer before sealing `seed.db`. Process:
- Trainer goes to their training-DB Settings → enters the operator's key → saves.
- Trainer runs the "Export as seed.db" action (slice 1B.1), which strips historical transactions but **preserves** rows in the secrets store. (From Phase 3, bank-feed access tokens are the exception: they're stripped, because they belong to whoever logged in to the bank — §8.4, decision 2026-10-05 D13.)
- `seed.db` ships with the key in place. Operator's first launch re-encrypts it under their passphrase along with everything else.
- Operator can rotate the key at any time from Settings.

**Why this way:** keeps the operator from needing to know about Anthropic, billing, key formats, etc. on day one. They can replace the key later if billing concerns arise.

### 13.5 Updates after handoff

- Trainer occasionally produces a new MSI with improvements: new bundled `seed_rules_pack.json` version, bug fixes, new features.
- Operator installs the new MSI (uninstall-then-install, or in-place upgrade — Wix handles either).
- On launch, app compares the bundled `seed_rules_pack.json` version to the version recorded in `settings`. If newer, app shows a non-blocking "new training improvements available — review and apply?" prompt.
- Applying the pack:
  - **Non-destructive.** The operator's accumulated post-handoff data — their confirmations, their own rule additions, their corrections, their transactions — is never touched.
  - **Merges new rows.** Categories, rules, and geography rules that exist in the pack but not in the operator's DB are added.
  - **Conflicts surface as a diff.** Rules edited in the pack that already exist in the operator's DB are shown side-by-side; operator chooses keep-mine, take-trainer's, or merge-manually.
- The operator's data DB path is stable across updates — uninstalling the old MSI does not delete `%APPDATA%\FamilyOfficeRecon\`.

### 13.6 Phase 1 vs later phases

In Phase 1, updates are a manual install of a new MSI. No auto-update infrastructure. Auto-update (via Tauri's built-in updater or a separate Squirrel.Windows) is deferred to a later phase if the operator finds manual install painful.

### 13.7 Dev iteration workflow (Track A vs Track B)

The trainer iterates on app code far more often than on training data. The build pipeline separates these into two tracks so a typical code-change cycle doesn't drag training along with it.

**Track A — Application code iteration (the daily dev loop).**
- Inputs: source code + a pre-existing `build/seed.db`.
- Steps: edit code → `make installer` (runs React build → PyInstaller backend → Tauri compile → Wix MSI wrap).
- The build script reads `build/seed.db` as a binary asset; it does not open it, modify it, or run the wizard. seed.db is bundled into the MSI verbatim.
- If `build/seed.db` is missing, the build fails fast with a message pointing to Track B.
- Expected wall-clock: a few minutes. The wizard and pandas are never touched.

**Track B — Training refresh (rare; only when the seed actually needs updating).**
- Triggers: new historical data, refined categorization rules to bake in, a corrected canonical category list, a new operator API key, or an improved learned vendor map.
- Steps: open the dev app on Mac → load whatever historical data needs to flow into seed → walk the Section 8 wizard → run "Export as seed.db" → it overwrites `build/seed.db` in the repo.
- After Track B completes, the next Track A build picks up the refreshed seed automatically.

**What stays separate at all times:**
- The trainer's working DB (`~/Library/Application Support/FamilyOfficeRecon/db.sqlite` on Mac) — contains raw historical transactions, dev-side experimentation, anything the trainer wants. Never touched by either track.
- `build/seed.db` — the slim, shippable artefact. Written only by Track B. Read by Track A.
- The operator's working DB (their Windows `%APPDATA%`) — never touched by either track on the trainer's machine; only created/updated by the installed MSI on the operator's side.

**Repo conventions:**
- `build/seed.db` is gitignored.
- A `build/.gitkeep` keeps the directory in git so the build script can rely on it existing.
- A `build/README.md` documents the expected contents and how to produce one (one-line: "run the dev app, walk Section 8 wizard, click Export").
- CI builds (Phase 1 doesn't require CI but it's worth noting for later) need a way to obtain a `build/seed.db` without running the wizard — either by checking in an encrypted copy, by uploading via a CI secret, or by having the release process always run locally with the latest seed before pushing the tag. Recommend: release builds are produced locally for Phase 1; CI gets added later if needed.

**Rehearsing the operator's first launch locally.**
The dev "Reset to seed" action in Settings (slice 1B.2) deletes the local app-data DB, copies `build/seed.db` into its place, and restarts the first-launch flow. So the trainer can rehearse the handoff experience on Mac in 30 seconds without spinning up a Windows VM. The Windows VM smoke test in slice 1B.3 is still the canonical pre-release verification, but local rehearsal catches 80% of issues earlier.

### 13.8 Forward compatibility — multiple projects (deferred future capability)

Multiple projects (multiple isolated workspaces in the same install) is a planned future capability, not in Phase 1A, 1B, or Phase 2. This section documents the *forward-compatibility* constraints on current code so that adding it later is a localized change rather than a rewrite.

**Use cases that justify multi-project.**
- *Different families / different clients.* One operator helping reconcile for more than one family. Different people, buildings, cards. Cannot be done in one DB.
- *Financial-close snapshots.* "Freeze 2025 at year-end, start 2026 fresh." Useful if the trust or legal structure treats each year as a sealed book.
- *Sandbox.* Test a new categorization scheme on a copy without touching the real data.

A new calendar year alone does *not* justify a new project — date-windowed dashboards (§5.4) and the per-window reconciliation runs (§10) already handle that within a single DB.

**Proposed file layout** (when this is built):

```
~/Library/Application Support/FamilyOfficeRecon/        (macOS)
%APPDATA%\FamilyOfficeRecon\                            (Windows)
  active_project                  ← tiny pointer file holding the last-active project name
  projects/
    family-2026/
      db.sqlite                   ← encrypted with this project's own passphrase
      source_files/
    family-2027/
      db.sqlite                   ← may have a different passphrase
      ...
```

Each project is fully isolated at the encryption layer: switching projects locks the current DB, prompts for the target project's passphrase, and unlocks the target.

**Forward-compat constraints on Phase 1A/1B code.**
- `app/config.py` resolves `data_dir` and `db_path` once at module load. **Keep these as derived values, not constants.** When multi-project lands, `db_path` becomes `data_dir / "projects" / active_project / "db.sqlite"` — a single localized change. Code that wants the DB path should always call `settings.db_path`, never hardcode it.
- The Tauri / sidecar packaging in §13.1 puts user data under `%APPDATA%\FamilyOfficeRecon\` and program files in `C:\Program Files\FamilyOfficeRecon\`. The eventual `projects/` directory sits under the user-data root, so the program-files layout doesn't change.
- `app/db.py`'s `lock()` / `unlock()` are already the correct primitive for "switch project" — lock current, unlock target. No refactor needed.
- The first-launch flow (§13.3) creates `db.sqlite` directly under the data root. When multi-project lands, first-launch creates `projects/default/db.sqlite` instead, and writes `default` to `active_project`. Existing users get a one-time migration that moves their `db.sqlite` into `projects/default/`.
- The `seed.db` bundled in the installer (§13.4) seeds the *default* project. Additional projects are created blank or by "copy from existing" (next bullet).

**Open design questions (deferred until this is built).**
- *Copy-from-existing UX.* When creating a new project, which data flows from the source project? Likely: cost centers, categories, rules, geography rules, learned vendor map. Not: transactions, source_files, reconciliation_runs, dedupe keys. But the precise list is best decided after at least one project has been lived in, so we know what's worth carrying over.
- *Cross-project shared resources.* Should the Anthropic API key be per-project (paranoid) or per-install (convenient)? Lean per-install — one key, one billing relationship, multiple projects on top.
- *Project archive vs delete.* What does "archive" mean — read-only? Hidden from picker? Exportable? Defer to when the first operator actually wants to archive one.

**When to build it.** Not before Phase 1A has been used on real data for several weeks. If at that point the trainer has only one workspace and no concrete second-workspace use case in mind, this stays deferred indefinitely without cost — the forward-compat constraints above are cheap. If a real second workspace becomes the driving need, this becomes its own phase (likely after Phase 2's reconciliation engine ships).

---

## 14. Open questions

Questions to decide before or during the relevant phase.

1. **Initial geography rules to seed.** The setup wizard collects each person's home city/state (with variants per §3.3) as a default `(city, variants, state) → person` rule (priority 1). Open: which specific overrides like `(NYC + variants, NY) + Travel → Joint` to seed at setup time vs. add later. Recommend seeding the home-city defaults only and adding category-specific overrides incrementally as the operator notices misattributions. (Slice 1A.8.)
2. **Bank for slice 1A.3's first ingestion adapter.** Recommend Chase if there is a Chase card with substantial history. Otherwise pick the one with the cleanest CSV.
3. **Anthropic model.** **RESOLVED 2026-06-13 → Sonnet 4.6 default**, operator-switchable from Settings (Sonnet 4.6 / Haiku 4.5 / Opus 4.8), stored in `settings.claude_model` (slice 1A.9). Still open (deferred past Phase 1A): a Haiku-cheap-pass / Sonnet-on-uncertainty two-tier cascade.
4. **Learned vendor map decay.** Should learned-map entries decay if not matched for N months? Default: no decay; the operator can re-point or **forget** an entry from the Rules tab's "Learned" section (shipped in 1A.7). (Note: the learned map is category-only and globally keyed in 1A.7; per-account scoping is deferred.)
5. **Phase 2 reconciliation default window.** Recommendation: calendar month with a 7-day lag buffer; operator can override per run. Open until Phase 2.
6. **Snooze duration options on the flag dock.** Recommendation: "1 day / 1 week / 1 month / pick date". Trivial; flagging for awareness.
7. **Trend dashboard time ranges in Phase 1A.** Assumed 30/90/365 day windows on personal entity dashboards. Confirm before slice 1A.11 (per-entity dashboards).
8. **Seed pack contents.** Section 13.5 describes a non-destructive update mechanism. Open: does the pack include *just* trainer-authored rules, or also a refreshed learned vendor map (which would risk overwriting the operator's accumulated learnings)? Recommend: pack ships rules + geography rules only; learned vendor map is always operator-owned post-handoff.
9. **MSI signing.** Unsigned MSIs trigger Windows SmartScreen warnings ("Unknown publisher"). Open: buy a code-signing certificate (~$200/yr) or instruct the operator to click through SmartScreen on first install? Recommend: click-through for Phase 1B; revisit when sharing more broadly.

---

## Verification (how Phase 1 success is checked)

End-to-end test the trainer runs at the end of slice 1B.3, on a clean Windows VM:

1. **Install.** Run the MSI on a fresh Windows VM. Confirm clean install with no Program Files leftovers from prior runs.
2. **First launch.** App opens. First-run wizard prompts for passphrase. Set a new passphrase. App proceeds, opens the grid.
3. **Trained state intact.** Open the rules UI flat view. Confirm all trainer-authored rules + geography rules + canonical categories are present. Open Settings → API keys. Confirm the Anthropic key field shows "set" without revealing the value.
4. **Daily loop — ingest.** Upload a real credit-card CSV via drag-and-drop. Confirm the column-mapping UI either auto-applies a remembered mapping or prompts cleanly. Confirm the import completes and rows land in the grid.
5. **Sign convention spot check.** Find a known charge: amount negative. Find a known refund/credit: amount positive.
6. **Dedupe.** Re-upload the same CSV. Confirm zero new rows. Trigger "force-import as new" on one row; confirm it lands as a duplicate.
7. **Categorization.** Open the grid filtered to "yellow & red." Spot-check a green row: it matched a trainer-authored rule, and the side panel shows the matched rule. Spot-check a yellow row: the side panel shows confidence between 0.6 and 0.9 with a clear reasoning trail.
8. **Inline edit.** Click a yellow Category cell. Search the dropdown, select a category, ENTER. Confirm the row turns green and the side panel reflects the manual override.
9. **Bulk edit with rule write-back.** Filter to all rows with merchant containing "STARBUCKS." Select all. Apply Category=Coffee, Cost-center=Joint, tick "Save as rule." Confirm the toast offers a one-off rule "STARBUCKS → Joint / Coffee." Edit the rule, confirm priority is sane. Save.
10. **Geography rule.** Find a transaction in NYC tagged Travel. Confirm cost center = Joint via the `(NYC) + Travel → Joint` override rule. Find a transaction in NYC tagged Groceries. Confirm cost center = Curtis via the `(NYC) → Curtis` default rule.
11. **Claude API fallback.** Upload a transaction with a fully novel merchant in an unknown city. Confirm the side panel shows `categorizer_source = 'claude_api'` and the scrubbed payload contains no family-member names.
12. **Flag dock.** Confirm the dock shows current yellow/red counts. Click a transaction entry — grid filters to that row, side panel opens. Click a recurring-expectation entry — navigates to the rules editor.
13. **Dashboards.** Open a business entity dashboard. Confirm the running tally equals the signed sum of charges to that entity since `reconciliation_start_date`. Open a personal entity dashboard. Confirm the stacked-bar matches manual math on a small sample.
14. **Update flow.** Produce a slightly newer MSI with one extra trainer-authored rule. Install over the existing app. Confirm operator's data is preserved. Confirm the "new training improvements available" prompt appears. Apply. Confirm the new rule appears in the rules UI.

Phase 1B ships when steps 1–14 all pass on a Windows VM and again on the operator's actual machine during the handoff. (Phase 1A is considered "shipped" when the trainer has lived in the Mac dev app on real CSV data for several weeks without intervention.)
