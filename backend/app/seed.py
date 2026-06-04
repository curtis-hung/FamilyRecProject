"""Seed the canonical fixed data on a fresh DB:
- Sentinel cost centers and the sentinel category.
- Personal cost centers (Francis, Peggy, Curtis, Jarett, Joint).
- Starter canonical category list (per architecture.md §9 / Slice 1A.2).

Idempotent: safe to call on every unlock. Uses slug uniqueness to skip rows
that already exist. Per `docs/architecture.md` §1 sentinel rows are real,
populated values; this module is the only place they're authored.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Category, CostCenter

# (slug, name, kind, is_sentinel)
SENTINEL_COST_CENTERS = [
    ("unassigned-personal", "Unassigned-Personal", "personal", True),
    ("unassigned-business", "Unassigned-Business", "business", True),
    ("needs-review", "Needs-Review", "personal", True),
]

# Per docs/architecture.md §1: Francis, Peggy, Curtis, Jarett, Joint.
DEFAULT_PERSONAL_COST_CENTERS = [
    ("francis", "Francis", "personal"),
    ("peggy", "Peggy", "personal"),
    ("curtis", "Curtis", "personal"),
    ("jarett", "Jarett", "personal"),
    ("joint", "Joint", "personal"),
]

# Slice 1A.2: small starter list so the grid can categorize from day one.
# The historical-Excel wizard (1B.1) will *propose additions*, not replace this.
STARTER_CATEGORIES = [
    ("groceries", "Groceries"),
    ("utilities", "Utilities"),
    ("dining", "Dining"),
    ("travel", "Travel"),
    ("repairs", "Repairs"),
    ("gas", "Gas"),
    ("entertainment", "Entertainment"),
    ("healthcare", "Healthcare"),
    ("shopping", "Shopping"),
    ("other", "Other"),
]

SENTINEL_CATEGORY = ("uncategorized", "Uncategorized")


def seed_all(session: Session) -> None:
    """Idempotently insert sentinels, default people, and starter categories."""
    existing_cc_slugs = {s for (s,) in session.query(CostCenter.slug).all()}
    existing_cat_slugs = {s for (s,) in session.query(Category.slug).all()}

    for slug, name, kind, is_sentinel in SENTINEL_COST_CENTERS:
        if slug in existing_cc_slugs:
            continue
        session.add(CostCenter(slug=slug, name=name, kind=kind, is_sentinel=is_sentinel))

    for slug, name, kind in DEFAULT_PERSONAL_COST_CENTERS:
        if slug in existing_cc_slugs:
            continue
        session.add(CostCenter(slug=slug, name=name, kind=kind, is_sentinel=False))

    # Sentinel category — fixed sort_order=0 so listings can rely on the
    # sentinel position not drifting.
    if SENTINEL_CATEGORY[0] not in existing_cat_slugs:
        session.add(
            Category(
                slug=SENTINEL_CATEGORY[0],
                name=SENTINEL_CATEGORY[1],
                is_sentinel=True,
                is_active=True,
                sort_order=0,
            )
        )

    # Starter categories use the ordering of STARTER_CATEGORIES (stride 10),
    # so the operator sees a sensible initial sort instead of all-999.
    for i, (slug, name) in enumerate(STARTER_CATEGORIES, start=1):
        if slug in existing_cat_slugs:
            continue
        session.add(
            Category(slug=slug, name=name, is_active=True, sort_order=i * 10)
        )

    session.flush()
