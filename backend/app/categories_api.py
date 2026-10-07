"""Categories REST resource — canonical list management.

Sentinel rules (per docs/architecture.md §2.1):
- The sentinel `Uncategorized` category is returned in listings but never
  renamed, deactivated, deleted, or reordered.

Lifecycle of a category:
- Created via POST → sort_order = max(non-sentinel sort_order) + 10.
- Renamed via PATCH → preserves sort_order.
- Deactivated via PATCH → still visible in management UI, hidden from grid
  dropdowns and active-only listings. Reversible.
- Deleted via DELETE → permanent. By default, blocked if any transaction
  still references the category (returns 409 with the count). Pass
  `?cascade=true` to also delete the referencing transactions.
- Reordered via PUT /reorder → bulk assigns sort_order based on the supplied
  ordered list of ids.
- Reassignment via POST /{from_id}/reassign-to/{to_id} → moves all
  transactions tagged with the source category to the target. Useful for
  "I deactivated X and want to consolidate its history into Other" and for
  emptying the sentinel `Uncategorized` into a real category in bulk.

Each listed category carries a `transaction_count` so the panel can show
"N transactions" inline and decide which actions to expose.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_session
from app.models import Category, Transaction

router = APIRouter(prefix="/api/categories", tags=["categories"])


def _slugify(name: str) -> str:
    return (
        name.strip()
        .lower()
        .replace(" ", "-")
        .replace("/", "-")
        .replace("'", "")
        .replace(",", "")
    )


class CategoryOut(BaseModel):
    id: int
    name: str
    slug: str
    is_active: bool
    is_sentinel: bool
    proposed_by: Optional[str] = None
    sort_order: int
    exclude_from_totals: bool = False  # card payments / transfers / interest
    transaction_count: int = 0

    model_config = {"from_attributes": True}


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class CategoryPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    is_active: Optional[bool] = None
    exclude_from_totals: Optional[bool] = None


class ReorderBody(BaseModel):
    ids: list[int] = Field(min_length=1)


class ReassignResult(BaseModel):
    moved: int


def _serialize_with_count(s: Session, cat: Category) -> CategoryOut:
    count = (
        s.query(func.count(Transaction.id)).filter_by(category_id=cat.id).scalar() or 0
    )
    return CategoryOut(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        is_active=cat.is_active,
        is_sentinel=cat.is_sentinel,
        proposed_by=cat.proposed_by,
        sort_order=cat.sort_order,
        exclude_from_totals=cat.exclude_from_totals,
        transaction_count=count,
    )


@router.get("", response_model=list[CategoryOut])
def list_categories(
    include_sentinels: bool = False,
    only_active: bool = False,
    s: Session = Depends(get_session),
) -> list[CategoryOut]:
    # Compute transaction counts once via a single grouped query, then join in
    # Python — clearer than a SQL-level outer join for ~tens of categories.
    counts = dict(
        s.execute(
            select(Transaction.category_id, func.count(Transaction.id)).group_by(
                Transaction.category_id
            )
        ).all()
    )

    q = s.query(Category)
    if not include_sentinels:
        q = q.filter(Category.is_sentinel.is_(False))
    if only_active:
        q = q.filter(Category.is_active.is_(True))
    cats = q.order_by(Category.sort_order, Category.name).all()
    return [
        CategoryOut(
            id=c.id,
            name=c.name,
            slug=c.slug,
            is_active=c.is_active,
            is_sentinel=c.is_sentinel,
            proposed_by=c.proposed_by,
            sort_order=c.sort_order,
            exclude_from_totals=c.exclude_from_totals,
            transaction_count=counts.get(c.id, 0),
        )
        for c in cats
    ]


@router.post("", response_model=CategoryOut, status_code=201)
def create_category(body: CategoryCreate, s: Session = Depends(get_session)) -> CategoryOut:
    slug = _slugify(body.name)
    existing = (
        s.query(Category)
        .filter((Category.slug == slug) | (Category.name == body.name))
        .first()
    )
    if existing:
        raise HTTPException(status_code=409, detail=f"Category already exists: {body.name}")
    max_so = (
        s.query(func.coalesce(func.max(Category.sort_order), 0))
        .filter(Category.is_sentinel.is_(False))
        .scalar()
    ) or 0
    cat = Category(name=body.name, slug=slug, is_active=True, sort_order=max_so + 10)
    s.add(cat)
    s.flush()
    return _serialize_with_count(s, cat)


@router.patch("/{cat_id}", response_model=CategoryOut)
def patch_category(
    cat_id: int, body: CategoryPatch, s: Session = Depends(get_session)
) -> CategoryOut:
    cat = s.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if cat.is_sentinel:
        raise HTTPException(status_code=400, detail="Sentinel categories cannot be modified")
    if body.name is not None:
        new_slug = _slugify(body.name)
        if new_slug != cat.slug:
            clash = (
                s.query(Category)
                .filter(Category.id != cat.id)
                .filter((Category.slug == new_slug) | (Category.name == body.name))
                .first()
            )
            if clash:
                raise HTTPException(status_code=409, detail=f"Name in use: {body.name}")
        cat.name = body.name
        cat.slug = new_slug
    if body.is_active is not None:
        cat.is_active = body.is_active
    if body.exclude_from_totals is not None:
        cat.exclude_from_totals = body.exclude_from_totals
    s.flush()
    return _serialize_with_count(s, cat)


@router.delete("/{cat_id}", status_code=204)
def delete_category(
    cat_id: int, cascade: bool = False, s: Session = Depends(get_session)
) -> Response:
    """Delete a category.

    Default behavior (cascade=false): blocks the delete if any transaction
    still references the category and returns 409 with the count. The
    operator is expected to either deactivate, reassign via POST
    /{from_id}/reassign-to/{to_id}, or pass `?cascade=true`.

    With cascade=true: also deletes every transaction tagged with this
    category, then deletes the category itself. This is destructive but
    not unrecoverable — re-uploading the source CSV will re-import any
    deleted rows because the dedupe key slot is freed.

    Sentinel categories cannot be deleted in any case.
    """
    cat = s.get(Category, cat_id)
    if cat is None:
        raise HTTPException(status_code=404, detail="Category not found")
    if cat.is_sentinel:
        raise HTTPException(status_code=400, detail="Sentinel categories cannot be deleted")

    in_use = s.query(func.count(Transaction.id)).filter_by(category_id=cat_id).scalar() or 0
    if in_use > 0 and not cascade:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{in_use} transaction(s) still use this category. Reassign them "
                f"to another category first, deactivate the category instead, "
                f"or retry with cascade=true to also delete those transactions."
            ),
        )
    if in_use > 0 and cascade:
        s.query(Transaction).filter_by(category_id=cat_id).delete(synchronize_session=False)
    s.delete(cat)
    s.flush()
    return Response(status_code=204)


@router.put("/reorder", response_model=list[CategoryOut])
def reorder_categories(body: ReorderBody, s: Session = Depends(get_session)) -> list[CategoryOut]:
    """Bulk-assign sort_order from the supplied ordered list of ids.

    Sentinels are ignored if included; their sort_order is held at 0. Any
    non-sentinel categories not mentioned in `ids` keep their existing
    sort_order, which means the supplied list can be a partial reorder.
    """
    cats = {c.id: c for c in s.query(Category).filter(Category.id.in_(body.ids)).all()}
    missing = [i for i in body.ids if i not in cats]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown category ids: {missing}")

    position = 10
    for cid in body.ids:
        cat = cats[cid]
        if cat.is_sentinel:
            continue
        cat.sort_order = position
        position += 10
    s.flush()

    counts = dict(
        s.execute(
            select(Transaction.category_id, func.count(Transaction.id)).group_by(
                Transaction.category_id
            )
        ).all()
    )
    return [
        CategoryOut(
            id=c.id,
            name=c.name,
            slug=c.slug,
            is_active=c.is_active,
            is_sentinel=c.is_sentinel,
            proposed_by=c.proposed_by,
            sort_order=c.sort_order,
            exclude_from_totals=c.exclude_from_totals,
            transaction_count=counts.get(c.id, 0),
        )
        for c in s.query(Category)
        .filter(Category.is_sentinel.is_(False))
        .order_by(Category.sort_order, Category.name)
        .all()
    ]


@router.post("/{from_id}/reassign-to/{to_id}", response_model=ReassignResult)
def reassign_transactions(
    from_id: int, to_id: int, s: Session = Depends(get_session)
) -> ReassignResult:
    """Move every transaction tagged with `from_id` to `to_id`.

    Useful for:
    - Emptying the sentinel `Uncategorized` into a real category in bulk
      ("recategorize every blank cell at once").
    - Consolidating a deactivated or to-be-deleted category's history into
      another category before deleting it.

    The target must be active and must not equal the source. The source
    may be any category, including the sentinel `Uncategorized`.
    """
    if from_id == to_id:
        raise HTTPException(status_code=400, detail="Source and target must differ")

    src = s.get(Category, from_id)
    dst = s.get(Category, to_id)
    if src is None:
        raise HTTPException(status_code=404, detail=f"Source category not found: {from_id}")
    if dst is None:
        raise HTTPException(status_code=404, detail=f"Target category not found: {to_id}")
    if not dst.is_active:
        raise HTTPException(
            status_code=400, detail="Target category is inactive; pick an active one"
        )

    moved = (
        s.query(Transaction)
        .filter_by(category_id=from_id)
        .update({"category_id": to_id}, synchronize_session=False)
    )
    s.flush()
    return ReassignResult(moved=moved)
