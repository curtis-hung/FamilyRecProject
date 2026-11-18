"""Adapter registry.

Banks are looked up by `accounts.bank`, matched case-insensitively against each
adapter's `bank_key` and `bank_display`. Only adapters listed here are
registered (docs/architecture.md §2.3: an adapter that fails its sign-convention
test must not be registered — keeping the list explicit makes that a deliberate
act rather than auto-discovery).
"""

from __future__ import annotations

from app.ingest.adapters.base import IngestAdapter
from app.ingest.adapters.bofa import BankOfAmericaAdapter
from app.ingest.adapters.generic import GenericAdapter
from app.ingest.adapters.issuers import IssuerAdapter
from app.ingest.templates import TEMPLATES

# Bank of America keeps its own adapter (its near-miss guesser); every other
# issuer comes from its template (decision 2026-11-18). Generic stays last.
_ADAPTERS: list[IngestAdapter] = [
    BankOfAmericaAdapter(),
    *(IssuerAdapter(t) for t in TEMPLATES if t.key != "bofa"),
    GenericAdapter(),
]


class UnknownBankError(Exception):
    """Raised when an account's bank has no registered ingestion adapter."""


def available_banks() -> list[dict[str, str]]:
    """List registered banks for the account-creation UI."""
    return [{"key": a.bank_key, "display": a.bank_display} for a in _ADAPTERS]


def get_adapter(bank: str | None) -> IngestAdapter:
    if not bank:
        raise UnknownBankError("Account has no bank set; cannot pick an ingestion adapter.")
    needle = bank.strip().lower()
    for a in _ADAPTERS:
        if needle in (a.bank_key.lower(), a.bank_display.lower()):
            return a
    raise UnknownBankError(
        f"No ingestion adapter for bank {bank!r}. Registered: "
        + ", ".join(a.bank_display for a in _ADAPTERS)
    )
