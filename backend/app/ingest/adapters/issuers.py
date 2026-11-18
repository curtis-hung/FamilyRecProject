"""One ingestion adapter per issuer template (decision 2026-11-18).

Each adapter is built from its template in `app/ingest/templates.py`: the
issuer's name for the card's Bank dropdown, and its amount style as the default
for a layout the template doesn't recognise. The suggested mapping itself comes
from the template, matched on the file's headers (the base class does that), so
a template change is the one place to update an issuer's layout.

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
        self.flip_sign = template.mapping.get("amount_style") == "positive_out"

    @property
    def default_amount_style(self) -> str:
        return str(self.template.mapping.get("amount_style") or "signed")
