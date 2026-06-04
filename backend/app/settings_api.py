"""Settings key/value store + setup-wizard commit endpoint.

The wizard collects family members (already seeded), buildings (new), and
the reconciliation start date in a single dialog and commits them
atomically via POST /api/setup.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import CostCenter, Setting

router = APIRouter(tags=["settings"])

SETUP_COMPLETED_KEY = "setup_completed"
RECONCILIATION_START_DATE_KEY = "reconciliation_start_date"


# ─── Generic key/value endpoints ────────────────────────────────────────────────


class SettingOut(BaseModel):
    key: str
    value: str


@router.get("/api/settings/{key}", response_model=SettingOut)
def get_setting(key: str, s: Session = Depends(get_session)) -> SettingOut:
    row = s.get(Setting, key)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Setting not found: {key}")
    return SettingOut(key=row.key, value=row.value)


# ─── Setup wizard ──────────────────────────────────────────────────────────────


class SetupStatus(BaseModel):
    completed: bool
    reconciliation_start_date: Optional[date] = None


@router.get("/api/setup/status", response_model=SetupStatus)
def setup_status(s: Session = Depends(get_session)) -> SetupStatus:
    done_row = s.get(Setting, SETUP_COMPLETED_KEY)
    rsd_row = s.get(Setting, RECONCILIATION_START_DATE_KEY)
    completed = bool(done_row and done_row.value == "true")
    rsd = date.fromisoformat(rsd_row.value) if rsd_row else None
    return SetupStatus(completed=completed, reconciliation_start_date=rsd)


class SetupPersonInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class SetupBuildingInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    notes: Optional[str] = None


class SetupCommit(BaseModel):
    people: list[SetupPersonInput] = Field(min_length=1)
    buildings: list[SetupBuildingInput]
    reconciliation_start_date: date


def _slugify(name: str) -> str:
    return (
        name.strip().lower().replace(" ", "-").replace("/", "-").replace("'", "").replace(",", "")
    )


@router.post("/api/setup", response_model=SetupStatus)
def commit_setup(body: SetupCommit, s: Session = Depends(get_session)) -> SetupStatus:
    """Atomically:
    - Add any people the trainer typed that don't already exist (the defaults
      Francis/Peggy/Curtis/Jarett/Joint are pre-seeded; this only adds new
      ones).
    - Add buildings as business cost centers.
    - Persist reconciliation_start_date and mark setup completed.

    Idempotent: re-running with the same payload is a no-op aside from updating
    the start date and the completed flag.
    """
    # People — seeded names are already present; this only adds new ones.
    for p in body.people:
        slug = _slugify(p.name)
        if s.query(CostCenter).filter_by(slug=slug).first():
            continue
        s.add(CostCenter(kind="personal", name=p.name, slug=slug))

    # Buildings.
    for b in body.buildings:
        slug = _slugify(b.name)
        clash = s.query(CostCenter).filter_by(slug=slug).first()
        if clash:
            if clash.kind != "business":
                raise HTTPException(
                    status_code=409,
                    detail=f"Name '{b.name}' already used as a {clash.kind} cost center",
                )
            # Update notes if changed.
            if b.notes and clash.notes != b.notes:
                clash.notes = b.notes
            continue
        s.add(CostCenter(kind="business", name=b.name, slug=slug, notes=b.notes))

    # Settings.
    rsd = s.get(Setting, RECONCILIATION_START_DATE_KEY)
    if rsd is None:
        s.add(Setting(key=RECONCILIATION_START_DATE_KEY, value=body.reconciliation_start_date.isoformat()))
    else:
        rsd.value = body.reconciliation_start_date.isoformat()

    done = s.get(Setting, SETUP_COMPLETED_KEY)
    if done is None:
        s.add(Setting(key=SETUP_COMPLETED_KEY, value="true"))
    else:
        done.value = "true"

    s.flush()
    return SetupStatus(completed=True, reconciliation_start_date=body.reconciliation_start_date)
