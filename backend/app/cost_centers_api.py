"""Cost-centers REST resource.

Per docs/architecture.md §1.1 sentinel rows can be returned in listings but
cannot be renamed or deleted. We expose `is_sentinel` to the client; the UI
hides them by default.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import CostCenter

router = APIRouter(prefix="/api/cost-centers", tags=["cost-centers"])


def _slugify(name: str) -> str:
    return (
        name.strip()
        .lower()
        .replace(" ", "-")
        .replace("/", "-")
        .replace("'", "")
        .replace(",", "")
    )


class CostCenterOut(BaseModel):
    id: int
    kind: str
    name: str
    slug: str
    is_sentinel: bool
    is_active: bool
    notes: Optional[str] = None

    model_config = {"from_attributes": True}


class CostCenterCreate(BaseModel):
    kind: str = Field(pattern="^(personal|business)$")
    name: str = Field(min_length=1, max_length=80)
    notes: Optional[str] = None


class CostCenterPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    is_active: Optional[bool] = None
    notes: Optional[str] = None


@router.get("", response_model=list[CostCenterOut])
def list_cost_centers(
    include_sentinels: bool = False,
    only_active: bool = False,
    s: Session = Depends(get_session),
) -> list[CostCenterOut]:
    q = s.query(CostCenter)
    if not include_sentinels:
        q = q.filter(CostCenter.is_sentinel.is_(False))
    if only_active:
        q = q.filter(CostCenter.is_active.is_(True))
    return [CostCenterOut.model_validate(c) for c in q.order_by(CostCenter.kind, CostCenter.name)]


@router.post("", response_model=CostCenterOut, status_code=201)
def create_cost_center(body: CostCenterCreate, s: Session = Depends(get_session)) -> CostCenterOut:
    slug = _slugify(body.name)
    existing = s.query(CostCenter).filter((CostCenter.slug == slug) | (CostCenter.name == body.name)).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"Cost center already exists: {body.name}")
    cc = CostCenter(kind=body.kind, name=body.name, slug=slug, notes=body.notes)
    s.add(cc)
    s.flush()
    return CostCenterOut.model_validate(cc)


@router.patch("/{cc_id}", response_model=CostCenterOut)
def patch_cost_center(
    cc_id: int, body: CostCenterPatch, s: Session = Depends(get_session)
) -> CostCenterOut:
    cc = s.get(CostCenter, cc_id)
    if cc is None:
        raise HTTPException(status_code=404, detail="Cost center not found")
    if cc.is_sentinel:
        raise HTTPException(status_code=400, detail="Sentinel cost centers cannot be modified")
    if body.name is not None:
        new_slug = _slugify(body.name)
        if new_slug != cc.slug:
            clash = (
                s.query(CostCenter)
                .filter(CostCenter.id != cc.id)
                .filter((CostCenter.slug == new_slug) | (CostCenter.name == body.name))
                .first()
            )
            if clash:
                raise HTTPException(status_code=409, detail=f"Name in use: {body.name}")
        cc.name = body.name
        cc.slug = new_slug
    if body.is_active is not None:
        cc.is_active = body.is_active
    if body.notes is not None:
        cc.notes = body.notes
    s.flush()
    return CostCenterOut.model_validate(cc)
