"""Settings key/value store + setup-wizard commit endpoint.

The wizard collects family members (already seeded), buildings (new), and
the reconciliation start date in a single dialog and commits them
atomically via POST /api/setup.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.ingest.location import normalize_state
from app.models import Category, CostCenter, GeographyRule, Setting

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


class ReconciliationStartDateUpdate(BaseModel):
    reconciliation_start_date: date


@router.put("/api/setup/reconciliation-start-date", response_model=SetupStatus)
def update_reconciliation_start_date(
    body: ReconciliationStartDateUpdate, s: Session = Depends(get_session)
) -> SetupStatus:
    """Change the reconciliation start date after setup.

    The dashboard building tally is the signed sum of a building's charges since
    this date (house-rules §8.2 invariant): moving it *earlier* pulls older
    charges into the tally, *later* excludes them. This only touches the one
    setting — it doesn't re-run the wizard, seed rules, or change any cost
    center. Reconciliation *runs* are unaffected (they use their own window)."""
    rsd = s.get(Setting, RECONCILIATION_START_DATE_KEY)
    if rsd is None:
        s.add(
            Setting(
                key=RECONCILIATION_START_DATE_KEY,
                value=body.reconciliation_start_date.isoformat(),
            )
        )
    else:
        rsd.value = body.reconciliation_start_date.isoformat()
    s.flush()
    done_row = s.get(Setting, SETUP_COMPLETED_KEY)
    completed = bool(done_row and done_row.value == "true")
    return SetupStatus(completed=completed, reconciliation_start_date=body.reconciliation_start_date)


class SetupPersonInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    # Optional home location → seeds a geography rule attributing charges in that
    # place to this person (slice 1A.8 / §3.3). State accepts a code or full name
    # and is normalized to a 2-letter code on save.
    home_city: Optional[str] = Field(default=None, max_length=120)
    home_state: Optional[str] = Field(default=None, max_length=40)
    home_variants: list[str] = Field(default_factory=list)


class SetupBuildingInput(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    notes: Optional[str] = None


class SetupOverrideInput(BaseModel):
    """A category-specific geography override, e.g. "NYC + Travel → Joint"."""

    cost_center_name: str = Field(min_length=1, max_length=80)
    category_name: str = Field(min_length=1, max_length=80)
    city: Optional[str] = Field(default=None, max_length=120)
    state: Optional[str] = Field(default=None, max_length=40)
    variants: list[str] = Field(default_factory=list)
    name: Optional[str] = Field(default=None, max_length=120)


class SetupCommit(BaseModel):
    people: list[SetupPersonInput] = Field(min_length=1)
    buildings: list[SetupBuildingInput]
    reconciliation_start_date: date
    geography_overrides: list[SetupOverrideInput] = Field(default_factory=list)


def _slugify(name: str) -> str:
    return (
        name.strip().lower().replace(" ", "-").replace("/", "-").replace("'", "").replace(",", "")
    )


def _clean_variants(variants: list[str]) -> list[str]:
    out: list[str] = []
    for v in variants:
        t = v.strip()
        if t and t not in out:
            out.append(t)
    return out


def _upsert_geography_rule(
    s: Session,
    *,
    name: Optional[str],
    cost_center_id: int,
    city: Optional[str],
    variants: list[str],
    state: Optional[str],
    match_category_id: Optional[int],
    priority: int,
) -> None:
    """Create a geography rule unless an equivalent one already exists (same
    cost center + city + state + category condition). Keeps setup idempotent so
    re-committing the wizard doesn't pile up duplicate rules."""
    city = (city or "").strip() or None
    variants = _clean_variants(variants)
    if not city and not variants and not state:
        return  # nothing to match on — skip
    existing = (
        s.query(GeographyRule)
        .filter_by(
            cost_center_id=cost_center_id,
            match_city=city,
            match_state=state,
            match_category_id=match_category_id,
        )
        .first()
    )
    if existing:
        return
    s.add(
        GeographyRule(
            name=name,
            match_city=city,
            match_city_variants=json.dumps(variants) if variants else None,
            match_state=state,
            match_category_id=match_category_id,
            cost_center_id=cost_center_id,
            priority=priority,
        )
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
        if not s.query(CostCenter).filter_by(slug=slug).first():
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

    s.flush()  # ensure new people/buildings have ids before seeding geography rules

    # Per-person home-location geography rules (priority 1): "anything in this
    # place → this person". State is normalized to a 2-letter code; an
    # unrecognized state is a clear 400 rather than a silently dead rule.
    for p in body.people:
        if not (p.home_city or p.home_state):
            continue
        person = s.query(CostCenter).filter_by(slug=_slugify(p.name)).first()
        if person is None:
            continue
        state = normalize_state(p.home_state) if p.home_state else None
        if p.home_state and state is None:
            raise HTTPException(status_code=400, detail=f"Unrecognized state for {p.name}: {p.home_state!r}")
        _upsert_geography_rule(
            s,
            name=f"{p.name} — home location",
            cost_center_id=person.id,
            city=p.home_city,
            variants=p.home_variants,
            state=state,
            match_category_id=None,
            priority=1,
        )

    # Category-specific overrides (priority 2): e.g. "NYC + Travel → Joint".
    for o in body.geography_overrides:
        cc = s.query(CostCenter).filter_by(slug=_slugify(o.cost_center_name)).first()
        if cc is None:
            raise HTTPException(status_code=400, detail=f"Unknown cost center in override: {o.cost_center_name!r}")
        cat = s.query(Category).filter_by(name=o.category_name).first()
        if cat is None:
            raise HTTPException(status_code=400, detail=f"Unknown category in override: {o.category_name!r}")
        state = normalize_state(o.state) if o.state else None
        if o.state and state is None:
            raise HTTPException(status_code=400, detail=f"Unrecognized state in override: {o.state!r}")
        _upsert_geography_rule(
            s,
            name=o.name or f"{o.city or o.state} + {o.category_name} → {o.cost_center_name}",
            cost_center_id=cc.id,
            city=o.city,
            variants=o.variants,
            state=state,
            match_category_id=cat.id,
            priority=2,
        )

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
