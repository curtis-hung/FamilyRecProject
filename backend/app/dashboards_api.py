"""Per-entity dashboards REST resource (slice 1A.11, §5.4).

`GET /api/dashboards` lists each real cost center with a headline number;
`GET /api/dashboards/{id}` returns the detail the dashboard view renders
(business running tally + 90-day sparkline, or personal spend-by-category over
rolling windows, plus recent transactions). Aggregation lives in app/dashboards.py.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import dashboards
from app.db import get_session

router = APIRouter(prefix="/api/dashboards", tags=["dashboards"])


class EntitySummaryOut(BaseModel):
    cost_center_id: int
    name: str
    kind: str
    headline_cents: int
    txn_count: int
    last_activity: Optional[date] = None
    tally_threshold_cents: Optional[int] = None
    tally_flagged: bool = False


class CategorySpendOut(BaseModel):
    name: str
    spend_cents: int


class WindowSpendOut(BaseModel):
    days: int
    label: str
    total_cents: int
    by_category: list[CategorySpendOut]


class SparkPointOut(BaseModel):
    date: date
    cents: int


class RecentTxnOut(BaseModel):
    id: int
    posted_date: date
    merchant: Optional[str] = None
    amount_cents: int
    category_name: str
    flag: str


class EntityDetailOut(BaseModel):
    cost_center_id: int
    name: str
    kind: str
    last_activity: Optional[date] = None
    txn_count: int
    reconciliation_start_date: Optional[date] = None
    tally_cents: int
    tally_threshold_cents: Optional[int] = None
    tally_flagged: bool = False
    cumulative: list[SparkPointOut]
    windows: list[WindowSpendOut]
    recent: list[RecentTxnOut]
    custom_window: Optional[WindowSpendOut] = None


@router.get("", response_model=list[EntitySummaryOut])
def list_dashboards(s: Session = Depends(get_session)) -> list[EntitySummaryOut]:
    return [
        EntitySummaryOut(
            cost_center_id=e.cost_center_id,
            name=e.name,
            kind=e.kind,
            headline_cents=e.headline_cents,
            txn_count=e.txn_count,
            last_activity=e.last_activity,
            tally_threshold_cents=e.tally_threshold_cents,
            tally_flagged=e.tally_flagged,
        )
        for e in dashboards.entity_summaries(s)
    ]


def _window_out(w: dashboards.WindowSpend) -> WindowSpendOut:
    return WindowSpendOut(
        days=w.days,
        label=w.label,
        total_cents=w.total_cents,
        by_category=[CategorySpendOut(name=c.name, spend_cents=c.spend_cents) for c in w.by_category],
    )


@router.get("/{cost_center_id}", response_model=EntityDetailOut)
def get_dashboard(
    cost_center_id: int,
    range_start: Optional[date] = None,
    range_end: Optional[date] = None,
    s: Session = Depends(get_session),
) -> EntityDetailOut:
    """Entity detail. Pass ``range_start`` + ``range_end`` to scope recent activity
    (and, for a person, spend-by-category) to a specific window instead of the
    preset 30d/90d/1y/All."""
    d = dashboards.entity_detail(s, cost_center_id, range_start=range_start, range_end=range_end)
    if d is None:
        raise HTTPException(status_code=404, detail="Cost center not found (or is a sentinel)")
    return EntityDetailOut(
        cost_center_id=d.cost_center_id,
        name=d.name,
        kind=d.kind,
        last_activity=d.last_activity,
        txn_count=d.txn_count,
        reconciliation_start_date=d.reconciliation_start_date,
        tally_cents=d.tally_cents,
        tally_threshold_cents=d.tally_threshold_cents,
        tally_flagged=d.tally_flagged,
        cumulative=[SparkPointOut(date=p.date, cents=p.cents) for p in d.cumulative],
        windows=[_window_out(w) for w in d.windows],
        recent=[
            RecentTxnOut(
                id=r.id,
                posted_date=r.posted_date,
                merchant=r.merchant,
                amount_cents=r.amount_cents,
                category_name=r.category_name,
                flag=r.flag,
            )
            for r in d.recent
        ],
        custom_window=_window_out(d.custom_window) if d.custom_window else None,
    )
