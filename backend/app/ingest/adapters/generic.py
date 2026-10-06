"""Generic ingestion adapter (slice 2.1).

For accounts whose bank has no dedicated adapter — notably the Phase 2 central
reimbursement (bank) account, where deposits are money-in (positive) and debits
are money-out (negative), which already matches our internal sign convention.

Sign convention: **trust the CSV's signs** (``flip_sign = False``). A statement
that already stores money-out as negative and money-in as positive imports
correctly. A bank that inverts that, or uses separate Debit / Credit columns, is
handled by the mapping's amount style (picked in the import form and saved per
card + layout) rather than a new adapter. The default `suggest_mapping` drives
the column-mapping UI, and the operator confirms it before importing.
"""

from __future__ import annotations

from app.ingest.adapters.base import IngestAdapter


class GenericAdapter(IngestAdapter):
    bank_key = "generic"
    bank_display = "Generic / Other"
    flip_sign = False
