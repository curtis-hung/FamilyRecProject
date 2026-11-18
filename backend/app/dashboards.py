"""Per-entity dashboard aggregation (slice 1A.11, docs/architecture.md §5.4).

Pure-ish: every function takes a Session and an injectable `today` (for tests).

Two metrics, by cost-center kind:
- **Business** — the running tally: the signed sum of everything tagged to the
  building **since `reconciliation_start_date`** (house-rules invariant: negative
  = the management company owes the family; positive = overpaid). Plus the balance
  over time: one point per day it changed, since the reconciliation start, ending
  today (the dashboard chart slices it to the selected window). Transactions before the
  reconciliation start are excluded from the tally (§8.2) — they're "already lived
  with".
- **Personal** — spend by category over rolling windows (30 / 90 / 365 days, and
  All-time). "Spend" = the magnitude of money-out (charges); credits aren't
  subtracted here so a category bar reads as "what went out".

Rows in a category marked "leave out of totals" (transfers, card payments,
interest — migration 0019) count toward neither metric; they still appear in the
recent list.

Both kinds also get a "recent transactions" list — all-time, newest first,
capped at 2,000 (searched and filtered client-side, so it must reach back far);
the dashboard's window selector filters it client-side.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from app.models import Category, CostCenter, Setting, Transaction, excluded_category_ids
from app.settings_api import RECONCILIATION_START_DATE_KEY

_SEVERITY = {"green": 0, "yellow": 1, "red": 2}
# (days, label). days=0 means all-time.
_WINDOWS: tuple[tuple[int, str], ...] = ((30, "30d"), (90, "90d"), (365, "1y"), (0, "All"))
_RECENT_CAP = 2000


@dataclass
class EntitySummary:
    cost_center_id: int
    name: str
    kind: str
    headline_cents: int  # business: signed tally since recon start; personal: total spend (out)
    txn_count: int
    last_activity: Optional[date]
    tally_threshold_cents: Optional[int] = None  # business only; §10 2.9
    tally_flagged: bool = False  # business tally out of expected range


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
    tally_threshold_cents: Optional[int] = None  # business only; §10 2.9
    tally_flagged: bool = False  # business tally out of expected range
    cumulative: list[SparkPoint] = field(default_factory=list)  # business balance over time
    windows: list[WindowSpend] = field(default_factory=list)  # personal by-category
    recent: list[RecentTxn] = field(default_factory=list)
    # Set only when the caller asked for a specific date range: spend-by-category
    # over that range (personal). `recent` is then scoped to the same range.
    custom_window: Optional[WindowSpend] = None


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


def tally_flagged(tally_cents: int, threshold_cents: Optional[int]) -> bool:
    """Whether a business building's running tally is 'out of expected range' (red,
    §10 2.9): a threshold is set AND the building is owed more than it
    (``tally < -threshold``) or is overpaid (``tally > 0``). No threshold set →
    never flagged (monitoring is opt-in per building)."""
    if threshold_cents is None:
        return False
    return tally_cents < -threshold_cents or tally_cents > 0


def entity_summaries(s: Session, today: Optional[date] = None) -> list[EntitySummary]:
    today = today or date.today()
    recon = _recon_start(s)

    # One grouped pass over all transactions instead of a query per cost center.
    # We compute both headline candidates for every cost center and pick the one
    # its kind needs below:
    #   - business signed tally = sum of amounts since the reconciliation start
    #     (all amounts if no recon date is set);
    #   - personal spend = sum of money-out magnitudes (credits contribute 0).
    # Rows in a left-out-of-totals category count as 0 in both.
    excluded = excluded_category_ids(s)
    amount = (
        case((Transaction.category_id.in_(excluded), 0), else_=Transaction.amount_cents)
        if excluded
        else Transaction.amount_cents
    )
    if recon is None:
        business_tally = func.sum(amount)
    else:
        business_tally = func.sum(case((Transaction.posted_date >= recon, amount), else_=0))
    personal_spend = func.sum(case((amount < 0, -amount), else_=0))
    agg = {
        cc_id: (biz, personal, count, last)
        for cc_id, biz, personal, count, last in s.query(
            Transaction.cost_center_id,
            business_tally,
            personal_spend,
            func.count(Transaction.id),
            func.max(Transaction.posted_date),
        )
        .group_by(Transaction.cost_center_id)
        .all()
    }

    out: list[EntitySummary] = []
    for cc in s.query(CostCenter).filter_by(is_active=True).order_by(CostCenter.kind, CostCenter.name).all():
        if cc.is_sentinel:
            continue
        threshold = cc.tally_threshold_cents if cc.kind == "business" else None
        row = agg.get(cc.id)
        if row is None:
            out.append(
                EntitySummary(cc.id, cc.name, cc.kind, 0, 0, None, tally_threshold_cents=threshold)
            )
            continue
        biz, personal, count, last = row
        headline = int(biz or 0) if cc.kind == "business" else int(personal or 0)
        flagged = cc.kind == "business" and tally_flagged(headline, threshold)
        out.append(
            EntitySummary(
                cc.id, cc.name, cc.kind, headline, int(count or 0), last,
                tally_threshold_cents=threshold, tally_flagged=flagged,
            )
        )
    return out


def entity_detail(
    s: Session,
    cost_center_id: int,
    today: Optional[date] = None,
    *,
    range_start: Optional[date] = None,
    range_end: Optional[date] = None,
) -> Optional[EntityDetail]:
    today = today or date.today()
    cc = s.get(CostCenter, cost_center_id)
    if cc is None or cc.is_sentinel:
        return None
    recon = _recon_start(s)
    # Only the columns the aggregations below touch — avoids hauling description
    # text and the full categorizer/audit columns into memory for every row.
    txns = (
        s.query(
            Transaction.id,
            Transaction.posted_date,
            Transaction.amount_cents,
            Transaction.merchant,
            Transaction.category_id,
            Transaction.category_flag,
            Transaction.entity_flag,
        )
        .filter(Transaction.cost_center_id == cc.id)
        .all()
    )
    cat_names = {c.id: c.name for c in s.query(Category).all()}
    last = max((t.posted_date for t in txns), default=None)
    # Every total below uses only rows that count (not transfers / card payments).
    excluded = set(excluded_category_ids(s))
    counted = [t for t in txns if t.category_id not in excluded]

    if cc.kind == "business":
        tally = sum(t.amount_cents for t in counted if recon is None or t.posted_date >= recon)
    else:
        tally = sum(_spend_out(t.amount_cents) for t in counted)

    cumulative: list[SparkPoint] = []
    if cc.kind == "business":
        # The running balance after each day it changed (oldest → newest), plus a
        # zero point the day before the first one and a closing point today, so
        # the chart can show any window — not just the last 12 weeks, which drew a
        # flat line for statements older than that.
        by_day: dict[date, int] = {}
        for t in counted:
            if recon is None or t.posted_date >= recon:
                by_day[t.posted_date] = by_day.get(t.posted_date, 0) + t.amount_cents
        running = 0
        for d in sorted(by_day):
            if not cumulative:
                cumulative.append(SparkPoint(d - timedelta(days=1), 0))
            running += by_day[d]
            cumulative.append(SparkPoint(d, running))
        if cumulative and cumulative[-1].date < today:
            cumulative.append(SparkPoint(today, running))

    windows: list[WindowSpend] = []
    if cc.kind == "personal":
        for days, label in _WINDOWS:
            start = date.min if days == 0 else today - timedelta(days=days)
            by: dict[int, int] = {}
            for t in counted:
                if t.posted_date >= start and t.amount_cents < 0:
                    by[t.category_id] = by.get(t.category_id, 0) + _spend_out(t.amount_cents)
            cats = sorted(
                (CategorySpend(cat_names.get(cid, "?"), v) for cid, v in by.items()),
                key=lambda c: -c.spend_cents,
            )
            windows.append(WindowSpend(days, label, sum(c.spend_cents for c in cats), cats))

    # Optional custom date range (the dashboard's "Custom" window): spend-by-category
    # over the range (personal), and scope `recent` to it. Computed from the txns
    # already in memory, so no extra query. An inverted range matches nothing.
    custom_window: Optional[WindowSpend] = None
    recent_src = txns
    if range_start is not None and range_end is not None:
        recent_src = [t for t in txns if range_start <= t.posted_date <= range_end]
        if cc.kind == "personal":
            by = {}
            for t in recent_src:
                if t.amount_cents < 0 and t.category_id not in excluded:
                    by[t.category_id] = by.get(t.category_id, 0) + _spend_out(t.amount_cents)
            cats = sorted(
                (CategorySpend(cat_names.get(cid, "?"), v) for cid, v in by.items()),
                key=lambda c: -c.spend_cents,
            )
            custom_window = WindowSpend(
                -1,
                f"{range_start.isoformat()} → {range_end.isoformat()}",
                sum(c.spend_cents for c in cats),
                cats,
            )

    # Most-recent activity (capped). Without a range this is all-time and the
    # preset window (30d / 90d / 1y / All) filters it client-side; with a range
    # it's already scoped above.
    recent = sorted(recent_src, key=lambda t: (t.posted_date, t.id), reverse=True)[:_RECENT_CAP]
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

    threshold = cc.tally_threshold_cents if cc.kind == "business" else None
    return EntityDetail(
        cost_center_id=cc.id,
        name=cc.name,
        kind=cc.kind,
        last_activity=last,
        txn_count=len(txns),
        reconciliation_start_date=recon,
        tally_cents=tally,
        tally_threshold_cents=threshold,
        tally_flagged=cc.kind == "business" and tally_flagged(tally, threshold),
        cumulative=cumulative,
        windows=windows,
        recent=recent_out,
        custom_window=custom_window,
    )
