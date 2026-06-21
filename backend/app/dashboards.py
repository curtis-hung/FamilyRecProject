"""Per-entity dashboard aggregation (slice 1A.11, docs/architecture.md §5.4).

Pure-ish: every function takes a Session and an injectable `today` (for tests).

Two metrics, by cost-center kind:
- **Business** — the running tally: the signed sum of everything tagged to the
  building **since `reconciliation_start_date`** (house-rules invariant: negative
  = the management company owes the family; positive = overpaid). Plus a weekly
  cumulative series over the last 90 days for a sparkline. Transactions before the
  reconciliation start are excluded from the tally (§8.2) — they're "already lived
  with".
- **Personal** — spend by category over rolling windows (30 / 90 / 365 days, and
  All-time). "Spend" = the magnitude of money-out (charges); credits aren't
  subtracted here so a category bar reads as "what went out".

Both kinds also get a 30-day "recent transactions" list.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Category, CostCenter, Setting, Transaction
from app.settings_api import RECONCILIATION_START_DATE_KEY

_SEVERITY = {"green": 0, "yellow": 1, "red": 2}
# (days, label). days=0 means all-time.
_WINDOWS: tuple[tuple[int, str], ...] = ((30, "30d"), (90, "90d"), (365, "1y"), (0, "All"))
_SPARK_WEEKS = 12  # 13 points incl. today


@dataclass
class EntitySummary:
    cost_center_id: int
    name: str
    kind: str
    headline_cents: int  # business: signed tally since recon start; personal: total spend (out)
    txn_count: int
    last_activity: Optional[date]


@dataclass
class CategorySpend:
    name: str
    spend_cents: int


@dataclass
class WindowSpend:
    days: int
    label: str
    total_cents: int
    by_category: list[CategorySpend] = field(default_factory=list)


@dataclass
class SparkPoint:
    date: date
    cents: int


@dataclass
class RecentTxn:
    id: int
    posted_date: date
    merchant: Optional[str]
    amount_cents: int
    category_name: str
    flag: str


@dataclass
class EntityDetail:
    cost_center_id: int
    name: str
    kind: str
    last_activity: Optional[date]
    txn_count: int
    reconciliation_start_date: Optional[date]
    tally_cents: int  # business: since recon start; personal: total spend all-time (out)
    cumulative: list[SparkPoint] = field(default_factory=list)  # business sparkline
    windows: list[WindowSpend] = field(default_factory=list)  # personal by-category
    recent: list[RecentTxn] = field(default_factory=list)


def _recon_start(s: Session) -> Optional[date]:
    row = s.get(Setting, RECONCILIATION_START_DATE_KEY)
    if row is None or not row.value:
        return None
    try:
        return date.fromisoformat(row.value)
    except ValueError:
        return None


def _effective(t: Transaction) -> str:
    return t.category_flag if _SEVERITY[t.category_flag] >= _SEVERITY[t.entity_flag] else t.entity_flag


def _spend_out(amount_cents: int) -> int:
    """Magnitude of money-out; 0 for credits (money-in)."""
    return -amount_cents if amount_cents < 0 else 0


def entity_summaries(s: Session, today: Optional[date] = None) -> list[EntitySummary]:
    today = today or date.today()
    recon = _recon_start(s)
    out: list[EntitySummary] = []
    for cc in s.query(CostCenter).filter_by(is_active=True).order_by(CostCenter.kind, CostCenter.name).all():
        if cc.is_sentinel:
            continue
        rows = (
            s.query(Transaction.amount_cents, Transaction.posted_date)
            .filter(Transaction.cost_center_id == cc.id)
            .all()
        )
        if not rows:
            out.append(EntitySummary(cc.id, cc.name, cc.kind, 0, 0, None))
            continue
        last = max(d for _, d in rows)
        if cc.kind == "business":
            headline = sum(a for a, d in rows if recon is None or d >= recon)
        else:
            headline = sum(_spend_out(a) for a, _ in rows)
        out.append(EntitySummary(cc.id, cc.name, cc.kind, headline, len(rows), last))
    return out


def entity_detail(s: Session, cost_center_id: int, today: Optional[date] = None) -> Optional[EntityDetail]:
    today = today or date.today()
    cc = s.get(CostCenter, cost_center_id)
    if cc is None or cc.is_sentinel:
        return None
    recon = _recon_start(s)
    txns = s.query(Transaction).filter(Transaction.cost_center_id == cc.id).all()
    cat_names = {c.id: c.name for c in s.query(Category).all()}
    last = max((t.posted_date for t in txns), default=None)

    if cc.kind == "business":
        tally = sum(t.amount_cents for t in txns if recon is None or t.posted_date >= recon)
    else:
        tally = sum(_spend_out(t.amount_cents) for t in txns)

    cumulative: list[SparkPoint] = []
    if cc.kind == "business":
        for w in range(_SPARK_WEEKS, -1, -1):
            d = today - timedelta(days=7 * w)
            c = sum(
                t.amount_cents
                for t in txns
                if t.posted_date <= d and (recon is None or t.posted_date >= recon)
            )
            cumulative.append(SparkPoint(d, c))

    windows: list[WindowSpend] = []
    if cc.kind == "personal":
        for days, label in _WINDOWS:
            start = date.min if days == 0 else today - timedelta(days=days)
            by: dict[int, int] = {}
            for t in txns:
                if t.posted_date >= start and t.amount_cents < 0:
                    by[t.category_id] = by.get(t.category_id, 0) + _spend_out(t.amount_cents)
            cats = sorted(
                (CategorySpend(cat_names.get(cid, "?"), v) for cid, v in by.items()),
                key=lambda c: -c.spend_cents,
            )
            windows.append(WindowSpend(days, label, sum(c.spend_cents for c in cats), cats))

    recent_start = today - timedelta(days=30)
    recent = sorted(
        (t for t in txns if t.posted_date >= recent_start),
        key=lambda t: (t.posted_date, t.id),
        reverse=True,
    )[:50]
    recent_out = [
        RecentTxn(
            id=t.id,
            posted_date=t.posted_date,
            merchant=t.merchant,
            amount_cents=t.amount_cents,
            category_name=cat_names.get(t.category_id, "?"),
            flag=_effective(t),
        )
        for t in recent
    ]

    return EntityDetail(
        cost_center_id=cc.id,
        name=cc.name,
        kind=cc.kind,
        last_activity=last,
        txn_count=len(txns),
        reconciliation_start_date=recon,
        tally_cents=tally,
        cumulative=cumulative,
        windows=windows,
        recent=recent_out,
    )
