"""Flag-dock data (slice 1A.10).

Computes what the persistent flag dock shows (docs/architecture.md §7):

- **Overdue recurring bills** — a recurring expectation that used to appear and
  then *didn't* show up when due. Detection is **coverage-aware** (the trainer's
  choice): we only judge a window we actually have data for, so months you simply
  haven't imported yet never raise a false "missing" alarm. The cadence is
  anchored on the bill's own history: project one period past the last time it was
  seen, and if we have data through that window but no matching charge landed,
  it's overdue. A never-before-seen expectation can't be overdue (nothing to be
  late). Snoozed entries are marked so the UI can hide them until the date.
- **Per-entity flag groups** — red/yellow transaction counts grouped by cost
  center, so the operator can jump straight to "Joint's 3 reds."

Pure-ish: all queries take a Session; `today` is injectable for tests.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models import (
    CategorizationObject,
    CostCenter,
    DockSnooze,
    SourceFile,
    Transaction,
)

_FREQ_MONTHS = {"monthly": 1, "quarterly": 3, "annual": 12}
_DEFAULT_TOLERANCE_DAYS = 7


@dataclass
class OverdueItem:
    rule_id: int
    name: str
    frequency: str
    expected_date: date  # when the next occurrence was due
    last_seen: date
    days_overdue: int
    entry_key: str
    snoozed_until: Optional[date] = None

    @property
    def is_snoozed(self) -> bool:
        return self.snoozed_until is not None


@dataclass
class EntityGroup:
    cost_center_id: int
    name: str
    kind: str
    red: int
    yellow: int


def add_months(d: date, months: int) -> date:
    """Add `months` to a date, clamping the day to the target month's length
    (Jan 31 + 1 month → Feb 28)."""
    total = d.month - 1 + months
    year = d.year + total // 12
    month = total % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _coverage_end(s: Session, expected_card_id: Optional[int]) -> Optional[date]:
    """Latest imported date for the bill's expected card, or across all credit
    cards when the expectation doesn't pin a card."""
    q = s.query(func.max(SourceFile.coverage_end))
    if expected_card_id is not None:
        q = q.filter(SourceFile.account_id == expected_card_id)
    else:
        q = q.filter(SourceFile.account_id.isnot(None))
    return q.scalar()


def overdue_recurring(s: Session, today: Optional[date] = None) -> list[OverdueItem]:
    today = today or date.today()
    snoozes = {z.entry_key: z.snoozed_until for z in s.query(DockSnooze).all()}
    items: list[OverdueItem] = []

    rules = (
        s.query(CategorizationObject)
        .filter(
            CategorizationObject.kind == "recurring_expectation",
            CategorizationObject.is_active.is_(True),
        )
        .all()
    )
    for r in rules:
        months = _FREQ_MONTHS.get(r.frequency or "")
        if months is None:  # 'custom' or unset → no defined cadence to be late against
            continue
        match_dates = [
            d
            for (d,) in s.query(Transaction.posted_date)
            .filter(
                or_(
                    Transaction.categorizer_ref_id == r.id,
                    Transaction.entity_ref_id == r.id,
                )
            )
            .all()
        ]
        if not match_dates:  # never seen → nothing to be overdue about
            continue
        last_seen = max(match_dates)
        tol = r.tolerance_days if r.tolerance_days is not None else _DEFAULT_TOLERANCE_DAYS
        expected = add_months(last_seen, months)
        window_start = expected - timedelta(days=tol)
        window_end = expected + timedelta(days=tol)

        cov_end = _coverage_end(s, r.expected_card_id)
        if cov_end is None or cov_end < window_end:
            continue  # we haven't imported through the window — can't call it missing yet

        if any(window_start <= d <= window_end for d in match_dates):
            continue  # it did appear in the window — on track

        entry_key = f"recurring:{r.id}"
        snoozed_until = snoozes.get(entry_key)
        if snoozed_until is not None and snoozed_until < today:
            snoozed_until = None  # expired snooze → active again
        items.append(
            OverdueItem(
                rule_id=r.id,
                name=r.name,
                frequency=r.frequency or "",
                expected_date=expected,
                last_seen=last_seen,
                days_overdue=max(0, (cov_end - expected).days),
                entry_key=entry_key,
                snoozed_until=snoozed_until,
            )
        )
    # Active (un-snoozed) first, then by how overdue.
    items.sort(key=lambda it: (it.is_snoozed, -it.days_overdue))
    return items


def entity_groups(s: Session) -> list[EntityGroup]:
    """Red/yellow transaction counts grouped by cost center (effective flag =
    max of the two sub-flags), for cost centers with anything needing attention."""
    severity = {"green": 0, "yellow": 1, "red": 2}
    tallies: dict[int, dict[str, int]] = {}
    for cc_id, cflag, eflag, n in (
        s.query(
            Transaction.cost_center_id,
            Transaction.category_flag,
            Transaction.entity_flag,
            func.count(Transaction.id),
        )
        .group_by(Transaction.cost_center_id, Transaction.category_flag, Transaction.entity_flag)
        .all()
    ):
        eff = cflag if severity[cflag] >= severity[eflag] else eflag
        if eff == "green":
            continue
        tallies.setdefault(cc_id, {"red": 0, "yellow": 0})[eff] += n

    groups: list[EntityGroup] = []
    for cc_id, t in tallies.items():
        cc = s.get(CostCenter, cc_id)
        if cc is None:
            continue
        groups.append(
            EntityGroup(cost_center_id=cc_id, name=cc.name, kind=cc.kind, red=t["red"], yellow=t["yellow"])
        )
    groups.sort(key=lambda g: (-g.red, -g.yellow, g.name))
    return groups
