# House Rules

These rules apply to all work on this project. They are non-negotiable. If a request would require breaking one of them, stop and surface the conflict to the user before proceeding.

## The three-axis tagging model

Every transaction in the system is tagged along exactly three axes. There is no untagged state.

- **Category** — what kind of spending (Utilities, Groceries, Travel, etc.), drawn from the canonical category list.
- **Personal vs. business** — household expense or buisness expense.
- **Cost center** — *who or what* this charge belongs to. If personal: a family member (Francis, Peggy, Curtis, Jarett) or Joint. If business: a building entity. A cost center is always one of these; never empty.

A "cost center" is a tag dimension, not a financial actor. Buildings do not have their own bank accounts or credit cards in this system. Cost centers exist to attribute spending for visibility (personal side) and to verify reimbursement (business side).

## The sign convention

The internal normalized schema uses one consistent sign convention regardless of source CSV conventions:

- **Money out** (credit card charges, debits) is stored as a **negative** amount.
- **Money in** (deposits, reimbursements, refunds, credits) is stored as a **positive** amount.

CSV normalization is responsible for translating each bank's convention into this internal one — via the saved column mapping's **amount style** (money out negative / money out positive / separate Debit + Credit columns), which the operator picks and sees in the live preview. Never assume a file's convention silently. Once normalized, all downstream logic (running tallies, reconciliation, dashboards) uses the same convention.

## The running-tally invariant

For each business cost center (building), the running tally is the sum of all transactions tagged to it across all accounts. The expected steady state is:

- **Zero** — fully reimbursed.
- **Negative** — the management company owes the family money for outstanding charges. This is the normal interim state between charge and reimbursement.
- **Positive** — overpaid; rare and worth flagging.

For each personal cost center (family member or Joint), the running tally is the total personal spend; the dashboard view of it is broken down by category.

## Yellow / red flagging

The system uses a deliberate two-tier flag color scheme:

- **Green** (no flag) — auto-categorized and entity-tagged confidently. No action.
- **Yellow** — the category is uncertain, or entity tagging was inferred (e.g. via location). The entity's running tally is still on track. Review when convenient.
- **Red** — entity tagging is uncertain, OR a recurring expectation didn't appear when it should have, OR a business entity's running tally is significantly out of expected range. Needs attention.

A persistent flag dock is visible at the top of the workspace at all times. Each flag entry is clickable and navigates the user directly to the underlying transaction, recurring expectation, or running-tally view that triggered it.

## Reconciliation is a windowed, explicit action (Phase 2)

Reconciliation is not a continuous background process. It is an explicit action the user runs over a defined date window. Before the reconcile button activates, the system verifies that all relevant CSVs (every credit card *and* the central account) cover the full window plus a configurable lag buffer. If coverage is incomplete, the system tells the user exactly which CSVs are missing or short, and the action is blocked.

Reconciliation matches **per entity per period**, not per individual charge. For each business cost center, sum the charges tagged to it within the window and sum the reimbursements credited to it (identified by entity name in the deposit description) and compare. Charges and reimbursements that don't balance within the window roll forward to subsequent windows. Lump-sum reimbursements covering charges spanning multiple periods are handled by carrying forward outstanding balances until they're settled, with an explicit "this deposit settles these charges" allocation step where the user confirms or adjusts the system's proposed match.

Reconciliation results are persisted. Settled charges stay settled. Outstanding balances carry forward. Every charge eventually reaches one of three states: matched, explicitly written off by the user with a note, or carried forward.

## Recurring expectations are unified objects

A "recurring expectation" is a single configuration object that simultaneously serves as a categorization rule, a recurrence expectation, and a dashboard configuration. Each one specifies:

- The cost center it belongs to.
- Merchant-matching criteria (vendor pattern, optional amount range, optional account constraint).
- The category and personal/business flag to assign.
- Expected frequency (e.g. monthly around day 5) and typical amount range.
- Which card the charge is normally expected to land on.
- Free-text notes for the categorizer and for human reference.

When a matching charge appears, the recurring expectation auto-tags it (green). When an expected charge doesn't appear by the expected window, the system raises a flag (red on the entity's running tally; informational guess in the entity view: "Building 1's electric bill normally arrives by the 8th and hasn't appeared yet").

Separately, simple **one-off rules** exist for non-recurring categorization patterns (e.g. "Home Depot over $200 on Mom's card → business, requires entity tagging"). Same form-based UI, fewer fields, no frequency.

## Rules and categories are user-facing

- Every rule, recurring expectation, category, threshold, and context note must be viewable and editable from the UI by a non-technical user.
- Never hardcode a categorization rule, category name, confidence threshold, merchant mapping, or recurring-charge expectation in source code. If something feels like it belongs in code, ask first — the default answer is "it goes in the rules store, exposed in the UI."
- Every categorized transaction must record and display which rule, recurring expectation, or Claude API call produced its category and entity tag, so the user can trace and edit the cause.
- When a user confirms or corrects a flagged transaction, prompt them in the UI to optionally turn that decision into a reusable rule. Always write the confirmation back to the lookup store; rule creation is an explicit user action.
- The categorizer may only assign categories from the canonical list. It may *propose* a new category but must flag it for human approval — never auto-create one.
- The Rules & Categories management UI offers both a flat view (all rules, sortable/filterable) and a per-entity view (all rules and recurring expectations attached to that cost center). The per-entity view is the natural home of each entity's dashboard.

## Location-based inference is allowed, with yellow flagging

Family members live in different cities (parents in CA, kids in NY and NC). The categorizer may use merchant location parsed from transaction descriptions as one signal in entity inference (e.g. a Manhattan grocery charge on a shared card is likely Kid 1). All location-inferred attributions are yellow-flagged for review; they are never silently confirmed.

## Security

- Never send names, account numbers, or card numbers to any external API. Before any Claude API call, scrub the payload down to exactly the fields enumerated below. If a feature would require sending more, stop and ask the user first.

  **Permitted fields in the Claude API payload (per transaction):**
  - `merchant` (extracted)
  - `description_raw` after scrubbing: strip card last4 patterns (`XXXX1234`, `*1234`, `····1234`), strings matching active family-member names (case-insensitive), and strings matching account display-name personal identifiers; collapse whitespace
  - `amount_cents` (integer)
  - `transaction_date`
  - `currency`
  - `location_city` and `location_state` if parsed
  - Recent confirmed `(merchant → category)` pairs from the learned vendor map as few-shot examples — merchant text and category names only
  - The candidate canonical category list (names only)
  - On the **entity-cascade** API call only (which runs after the category cascade has resolved): the resolved category, plus the anonymized *kinds* of available cost centers (`'personal'` / `'business'` with anonymized slugs like `Building-1`). Personal cost centers are never named to the API.

- **Personal cost-center identity (which family member) is never sent to the API.** The API may decide personal-vs-business and which building, but specific personal attribution is always resolved locally via geography rules, card default, or manual review. If a feature ever requires sending personal identity to an external API, stop and ask the user first.

- The SQLite database stays encrypted at rest using SQLCipher.
- No secrets or API keys in source code or committed files. Use a local config or environment file, and document how to set it.
- **Bank-data providers (Phase 3) are inbound-only.** The app may send a bank-feed provider only its own app credentials, per-connection access tokens, and provider account ids — never transaction data, names, tags, rules, or Claude output. Bank logins happen only inside the provider's connect widget; the app never sees or stores a bank password. Access tokens never ship in `seed.db`. Adding a provider or sending it anything more requires asking the user first. (Decision 2026-10-05.)

## Architecture and phasing

- Local-first, single machine. Developed on Mac, with Docker as the documented portability path. No remote hosting or multi-user auth.
- Stack: FastAPI (Python) backend, SQLite + SQLCipher, React frontend, pandas for data work.
- Build in phases. Do not begin a phase until the previous one is tested and approved by the user.
- The ingestion layer is a clean abstraction. All downstream logic operates on a single internal normalized transaction schema, regardless of source. Phase 3 will add an automated bank-feed source (Teller primary; see `docs/decisions.md` 2026-10-05) without changing downstream code.
- Do not build browser automation against bank websites under any circumstances.

## Working style

- Explain changes in plain language. The user is learning.
- Prefer fewer, well-explained changes over many opaque ones.
- When unsure, ask rather than guess.
- At the end of every session, update `docs/current-status.md` — keep it to **one page** (phase + gates, in progress, next, verification owed, known issues); move finished-slice detail to `docs/changelog.md`. Log new decisions to `docs/decisions.md` (newest first) and keep its index of decisions in force current.
- **Verification debt gate:** no new feature slice starts while more than 5 items are open in `current-status.md`'s "Verification owed" list. Bug fixes, and work that closes items (including browser end-to-end tests), are exempt.
- Small UX requests go in `docs/backlog.md` and are done in polish batches, not mid-slice.