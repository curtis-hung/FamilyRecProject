"""Flag-dock REST resource (slice 1A.10).

`GET /api/dock` returns the dock's actionable entries — overdue recurring bills
and per-entity red/yellow groups (see app/dock.py). Snooze/unsnooze hide an
overdue entry until a date. The red/yellow/green *counts* still come from the
existing `/api/transactions/flag-counts` (the grid already loads those).
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app import dock
from app.db import get_session
from app.models import DockSnooze

router = APIRouter(prefix="/api/dock", tags=["dock"])


class OverdueOut(BaseModel):
    rule_id: int
    name: str
    frequency: str
    expected_date: date
    last_seen: date
    days_overdue: int
    entry_key: str
    is_snoozed: bool
    snoozed_until: Optional[date] = None


class EntityGroupOut(BaseModel):
    cost_center_id: int
    name: str
    kind: str
    red: int
    yellow: int


class TallyAlertOut(BaseModel):
    cost_center_id: int
    name: str
    tally_cents: int
    threshold_cents: int


class DockOut(BaseModel):
    overdue: list[OverdueOut]
    overdue_active: int
    entity_groups: list[EntityGroupOut]
    tally_alerts: list[TallyAlertOut]


class SnoozeBody(BaseModel):
    entry_key: str
    until: date


@router.get("", response_model=DockOut)
def get_dock(s: Session = Depends(get_session)) -> DockOut:
    overdue = dock.overdue_recurring(s)
    return DockOut(
        overdue=[
            OverdueOut(
                rule_id=it.rule_id,
                name=it.name,
                frequency=it.frequency,
                expected_date=it.expected_date,
                last_seen=it.last_seen,
                days_overdue=it.days_overdue,
                entry_key=it.entry_key,
                is_snoozed=it.is_snoozed,
                snoozed_until=it.snoozed_until,
            )
            for it in overdue
        ],
        overdue_active=sum(1 for it in overdue if not it.is_snoozed),
        entity_groups=[
            EntityGroupOut(cost_center_id=g.cost_center_id, name=g.name, kind=g.kind, red=g.red, yellow=g.yellow)
            for g in dock.entity_groups(s)
        ],
        tally_alerts=[
            TallyAlertOut(
                cost_center_id=a.cost_center_id,
                name=a.name,
                tally_cents=a.tally_cents,
                threshold_cents=a.threshold_cents,
            )
            for a in dock.tally_alerts(s)
        ],
    )


@router.post("/snooze", response_model=DockOut)
def snooze(body: SnoozeBody, s: Session = Depends(get_session)) -> DockOut:
    if body.until < date.today():
        raise HTTPException(status_code=400, detail="Snooze date must be in the future")
    row = s.get(DockSnooze, body.entry_key)
    if row is None:
        s.add(DockSnooze(entry_key=body.entry_key, snoozed_until=body.until))
    else:
        row.snoozed_until = body.until
    s.flush()
    return get_dock(s)


@router.delete("/snooze/{entry_key}", response_model=DockOut)
def unsnooze(entry_key: str, s: Session = Depends(get_session)) -> DockOut:
    row = s.get(DockSnooze, entry_key)
    if row is not None:
        s.delete(row)
        s.flush()
    return get_dock(s)
