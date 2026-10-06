# Project: Family Office Expense Reconciliation Tool

Before doing any work on this project, read these documents in order:

1. `docs/house-rules.md` — non-negotiable rules. Apply to all work.
2. `docs/decisions.md` — log of decisions and their reasoning, including superseded ones (kept for history). Consult before re-opening settled questions.
3. `docs/architecture.md` — system design, data model, and phased plan. Populated at the end of the planning session.
4. `docs/current-status.md` — one page: phase gates, what's in progress, verification owed, what's next.

Consult as needed (not every session): `docs/changelog.md` (what was built, newest first, plus durable technical notes) and `docs/backlog.md` (small deferred requests).

## How we work together

- This is a long-running, phased project. Do not jump ahead of the current phase listed in `current-status.md`.
- The user is learning. Explain non-obvious changes in plain language. Prefer fewer, well-explained changes over many opaque ones.
- At the end of each working session, update `docs/current-status.md` (keep it to one page), add a short entry to `docs/changelog.md` for anything built, and if any meaningful decision was made, add a new entry to the top of `docs/decisions.md` (newest first) and update its index.
- Respect the verification-debt gate in `docs/house-rules.md`: no new feature slice while more than 5 items are open in the "Verification owed" ledger.
- If anything in this session conflicts with `docs/house-rules.md`, stop and surface the conflict to the user before proceeding.
- When in doubt about a design question, re-read `docs/decisions.md` for the reasoning behind prior choices before proposing alternatives.