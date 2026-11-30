"""One ingestion adapter per issuer template (decision 2026-11-18).

Each adapter is built from its template in `app/ingest/templates.py`: the
issuer's name for the card's Bank dropdown, and its amount style as the
*suggestion* for a layout the template doesn't recognise. The suggested mapping
itself comes from the template, matched on the file's headers (the base class
does that), so a template change is the one place to update an issuer's layout.

The fallback for a saved mapping **without** an amount style (saved before
2026-10-05) stays "signed", as it was for every adapter then. Otherwise
switching an existing card from Generic to, say, Amex would silently flip the
signs of its remembered mapping, and a re-upload would add reversed duplicates
(dedupe keys include the signed amount).

Each issuer has a sign-convention test (tests/test_issuer_templates.py):
importing a sample file lands purchases negative and payments positive. An
adapter without one must not be registered (architecture §2.3).
"""

from __future__ import annotations

from app.ingest.adapters.base import IngestAdapter
from app.ingest.templates import IssuerTemplate


class IssuerAdapter(IngestAdapter):
    def __init__(self, template: IssuerTemplate) -> None:
        self.template = template
        self.bank_key = template.key
        self.bank_display = template.display
        # flip_sign stays False: default_amount_style (the legacy fallback) is
        # "signed". The issuer's own style is only a suggestion for new layouts.

    @property
    def suggested_amount_style(self) -> str:
        return str(self.template.mapping.get("amount_style") or "signed")
