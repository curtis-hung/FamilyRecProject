# `build/` — installer build inputs

This directory holds artefacts the Phase 1B MSI build (slice 1B.2) consumes.

## `build/seed.db`

The shippable seed database. Gitignored. Produced by **Track B** — the Historical Excel import wizard (slice 1B.1) clicked through with `Export as seed.db`. Consumed by **Track A** — `make installer` reads it as a binary asset and bundles it into the MSI verbatim.

If `make installer` complains that `build/seed.db` is missing:

1. Boot the dev app (`make dev`).
2. Walk the Historical Excel wizard from `docs/architecture.md` §8.1.
3. Click **Export as seed.db** at the end of the wizard.
4. Re-run `make installer`.

See `docs/architecture.md` §13.7 for the full two-track workflow.
