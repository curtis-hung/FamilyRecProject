"""Accounts REST resource — credit-card management (slice 1A.3).

A credit card is an `accounts` row with `kind = 'credit_card'`: a display name,
the bank (which selects the ingestion adapter), the last 4 digits (used for
duplicate detection across CSVs in later slices), and an optional default cost
center (the soft prior for entity inference — never an override; see
docs/decisions.md 2026-06-04).

The single `central` account (Phase 2) is not creatable here — this resource
manages credit cards only.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db import get_session
from app.ingest.adapters import UnknownBankError, available_banks, get_adapter
from app.models import (
    Account,
    CostCenter,
    CsvColumnMapping,
    SourceFile,
    Transaction,
    TransactionEvent,
)

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


class AccountOut(BaseModel):
    id: int
    kind: str
    display_name: str
    bank: Optional[str] = None
    last4: Optional[str] = None
    default_cost_center_id: Optional[int] = None
    is_active: bool
    sort_order: int
    notes: Optional[str] = None
    transaction_count: int = 0

    model_config = {"from_attributes": True}


class AccountCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    bank: str = Field(min_length=1, max_length=40)
    last4: Optional[str] = Field(default=None, pattern=r"^\d{4}$")
    default_cost_center_id: Optional[int] = None
    notes: Optional[str] = None


class CentralCreate(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    bank: str = Field(default="generic", min_length=1, max_length=40)
    last4: Optional[str] = Field(default=None, pattern=r"^\d{4}$")
    notes: Optional[str] = None


class AccountPatch(BaseModel):
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    bank: Optional[str] = Field(default=None, min_length=1, max_length=40)
    last4: Optional[str] = Field(default=None, pattern=r"^\d{4}$")
    default_cost_center_id: Optional[int] = None
    is_active: Optional[bool] = None
    notes: Optional[str] = None


class BankOut(BaseModel):
    key: str
    display: str


class ReorderBody(BaseModel):
    ids: list[int] = Field(min_length=1)


def _validate_bank(bank: str) -> None:
    try:
        get_adapter(bank)
    except UnknownBankError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _validate_default_cc(s: Session, cc_id: Optional[int]) -> None:
    if cc_id is None:
        return
    cc = s.get(CostCenter, cc_id)
    if cc is None:
        raise HTTPException(status_code=400, detail=f"Cost center not found: {cc_id}")
    if cc.is_sentinel:
        raise HTTPException(status_code=400, detail="A sentinel cannot be a card default")


@router.get("/banks", response_model=list[BankOut])
def list_banks() -> list[BankOut]:
    """Registered ingestion banks, for the account-creation form's dropdown."""
    return [BankOut(**b) for b in available_banks()]


@router.get("", response_model=list[AccountOut])
def list_accounts(
    only_active: bool = False, s: Session = Depends(get_session)
) -> list[AccountOut]:
    counts = dict(
        s.query(Transaction.account_id, func.count(Transaction.id))
        .group_by(Transaction.account_id)
        .all()
    )
    q = s.query(Account).filter(Account.kind == "credit_card")
    if only_active:
        q = q.filter(Account.is_active.is_(True))
    return [
        _serialize(a, counts.get(a.id, 0))
        for a in q.order_by(Account.sort_order, Account.display_name).all()
    ]


def _serialize(a: Account, count: int) -> AccountOut:
    return AccountOut(
        id=a.id,
        kind=a.kind,
        display_name=a.display_name,
        bank=a.bank,
        last4=a.last4,
        default_cost_center_id=a.default_cost_center_id,
        is_active=a.is_active,
        sort_order=a.sort_order,
        notes=a.notes,
        transaction_count=count,
    )


@router.get("/central", response_model=Optional[AccountOut])
def get_central(s: Session = Depends(get_session)) -> Optional[AccountOut]:
    """The single central (reimbursement) account, or null if not set up yet."""
    acct = s.query(Account).filter(Account.kind == "central").first()
    if acct is None:
        return None
    count = s.query(func.count(Transaction.id)).filter_by(account_id=acct.id).scalar() or 0
    return _serialize(acct, count)


@router.post("/central", response_model=AccountOut, status_code=201)
def create_central(body: CentralCreate, s: Session = Depends(get_session)) -> AccountOut:
    """Create the one central reimbursement account (Phase 2). 409 if one exists."""
    _validate_bank(body.bank)
    if s.query(Account).filter(Account.kind == "central").first():
        raise HTTPException(status_code=409, detail="A central account already exists.")
    if s.query(Account).filter_by(display_name=body.display_name).first():
        raise HTTPException(status_code=409, detail=f"Account already exists: {body.display_name}")
    acct = Account(
        kind="central",
        display_name=body.display_name,
        bank=body.bank,
        last4=body.last4,
        default_cost_center_id=None,
        sort_order=0,
        notes=body.notes,
    )
    s.add(acct)
    s.flush()
    return _serialize(acct, 0)


@router.post("", response_model=AccountOut, status_code=201)
def create_account(body: AccountCreate, s: Session = Depends(get_session)) -> AccountOut:
    _validate_bank(body.bank)
    _validate_default_cc(s, body.default_cost_center_id)
    if s.query(Account).filter_by(display_name=body.display_name).first():
        raise HTTPException(status_code=409, detail=f"Account already exists: {body.display_name}")
    max_so = (
        s.query(func.coalesce(func.max(Account.sort_order), 0))
        .filter(Account.kind == "credit_card")
        .scalar()
    ) or 0
    acct = Account(
        kind="credit_card",
        display_name=body.display_name,
        bank=body.bank,
        last4=body.last4,
        default_cost_center_id=body.default_cost_center_id,
        sort_order=max_so + 10,
        notes=body.notes,
    )
    s.add(acct)
    s.flush()
    return _serialize(acct, 0)


@router.patch("/{account_id}", response_model=AccountOut)
def patch_account(
    account_id: int, body: AccountPatch, s: Session = Depends(get_session)
) -> AccountOut:
    acct = s.get(Account, account_id)
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if acct.kind != "credit_card":
        raise HTTPException(status_code=400, detail="Only credit-card accounts are editable here")

    if body.display_name is not None and body.display_name != acct.display_name:
        if s.query(Account).filter(Account.id != acct.id, Account.display_name == body.display_name).first():
            raise HTTPException(status_code=409, detail=f"Name in use: {body.display_name}")
        acct.display_name = body.display_name
    if body.bank is not None:
        _validate_bank(body.bank)
        acct.bank = body.bank
    if body.last4 is not None:
        acct.last4 = body.last4
    default_changed = False
    if "default_cost_center_id" in body.model_fields_set:
        _validate_default_cc(s, body.default_cost_center_id)
        default_changed = acct.default_cost_center_id != body.default_cost_center_id
        acct.default_cost_center_id = body.default_cost_center_id
    if body.is_active is not None:
        acct.is_active = body.is_active
    if body.notes is not None:
        acct.notes = body.notes
    s.flush()
    # Changing the card's default re-applies the cascade to its existing rows so
    # the new default shows up (it only fills the entity axis where no rule did,
    # and never overrides a manual edit).
    if default_changed:
        from app.transactions_api import recategorize_account

        recategorize_account(s, acct.id)
    count = s.query(func.count(Transaction.id)).filter_by(account_id=acct.id).scalar() or 0
    return _serialize(acct, count)


@router.put("/reorder", response_model=list[AccountOut])
def reorder_accounts(body: ReorderBody, s: Session = Depends(get_session)) -> list[AccountOut]:
    """Bulk-assign sort_order from the supplied ordered list of credit-card ids
    (same contract as PUT /api/categories/reorder)."""
    accts = {
        a.id: a
        for a in s.query(Account)
        .filter(Account.id.in_(body.ids), Account.kind == "credit_card")
        .all()
    }
    missing = [i for i in body.ids if i not in accts]
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown account ids: {missing}")

    position = 10
    for aid in body.ids:
        accts[aid].sort_order = position
        position += 10
    s.flush()

    counts = dict(
        s.query(Transaction.account_id, func.count(Transaction.id))
        .group_by(Transaction.account_id)
        .all()
    )
    return [
        _serialize(a, counts.get(a.id, 0))
        for a in s.query(Account)
        .filter(Account.kind == "credit_card")
        .order_by(Account.sort_order, Account.display_name)
        .all()
    ]


@router.delete("/{account_id}", status_code=204)
def delete_account(
    account_id: int, cascade: bool = False, s: Session = Depends(get_session)
) -> Response:
    """Delete a credit card.

    Default (cascade=false): blocked if any transaction references the card
    (409 with the count) — the operator should deactivate instead, or confirm
    cascade. With cascade=true: also deletes the card's transactions (and their
    audit events). Either way the card's source-file records and saved column
    mappings are removed. Deleted transactions are recoverable by re-importing
    the original CSV (the dedupe slot is freed).
    """
    acct = s.get(Account, account_id)
    if acct is None:
        raise HTTPException(status_code=404, detail="Account not found")
    if acct.kind != "credit_card":
        raise HTTPException(status_code=400, detail="Only credit-card accounts can be deleted here")

    in_use = s.query(func.count(Transaction.id)).filter_by(account_id=account_id).scalar() or 0
    if in_use > 0 and not cascade:
        raise HTTPException(
            status_code=409,
            detail=(
                f"{in_use} transaction(s) belong to this card. Deactivate it instead, "
                f"or retry with cascade=true to also delete those transactions."
            ),
        )
    if in_use > 0 and cascade:
        txn_ids = s.query(Transaction.id).filter_by(account_id=account_id)
        s.query(TransactionEvent).filter(
            TransactionEvent.transaction_id.in_(txn_ids)
        ).delete(synchronize_session=False)
        s.query(Transaction).filter_by(account_id=account_id).delete(synchronize_session=False)

    # Remove the card's upload bookkeeping regardless of cascade.
    s.query(SourceFile).filter_by(account_id=account_id).delete(synchronize_session=False)
    s.query(CsvColumnMapping).filter_by(account_id=account_id).delete(synchronize_session=False)
    s.delete(acct)
    s.flush()
    return Response(status_code=204)
