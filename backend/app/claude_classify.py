"""Claude API fallback for categorization (slice 1A.9).

The last layer of both cascades (docs/architecture.md §3.1 layer 5 / §3.2 layer 5).
It runs only when the rule / learned-map / geography / card-default layers have
all fallen through to a sentinel — i.e. for a genuinely novel transaction.

Design:
- **The network is isolated behind a `Transport`.** `AnthropicTransport` makes the
  real call (structured output via `messages.parse`, system prompt cached); tests
  inject a fake transport, so the suite never touches the network or spends money.
- **The classifier is the testable part** — it scrubs the payload (app/scrub.py),
  maps the model's answer back to local category/cost-center ids, creates
  `is_active=false` proposals for novel categories, flags by confidence, writes an
  audit event, and mutates the transaction. All of that is DB/pure logic.
- **Security:** only the house-rules-permitted fields leave the machine, and the
  entity call is never told which family member — it decides personal-vs-business
  and, for business, which anonymized building (`Building-1`, …). Personal always
  resolves locally to the `Unassigned-Personal` sentinel (the family member is
  decided by geography / card default / manual review, never by the API).

`build_classifier(s)` returns None when no key is set or the SDK isn't installed,
so every call site degrades gracefully to the existing sentinel behavior.
"""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Optional, Protocol, TypeVar

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.categorizer import flag_for_confidence
from app.models import (
    DEFAULT_CLAUDE_MODEL,
    SECRET_ANTHROPIC_API_KEY,
    SETTING_CLAUDE_MODEL,
    Category,
    CostCenter,
    LearnedVendorMap,
    Secret,
    Setting,
    Transaction,
    TransactionEvent,
)

logger = logging.getLogger("recon.claude")

CLAUDE_SOURCE = "claude_api"
_ENTITY_SENTINEL_SLUGS = ("unassigned-personal", "unassigned-business", "needs-review")
_UNCATEGORIZED_SLUG = "uncategorized"
_MAX_FEW_SHOT = 20
# How many transactions' API calls run in flight at once for a bulk run. The slow
# part is the network, so concurrency is the main lever; kept modest to stay well
# under Anthropic rate limits (the SDK also auto-retries 429s with backoff).
_BULK_CONCURRENCY = 6


# ─── Structured-output schemas (validated by messages.parse) ───────────────────


class CategoryDecision(BaseModel):
    category: str
    is_new_category: bool
    confidence: float
    reasoning: str


class EntityDecision(BaseModel):
    cost_center: str  # 'personal' or a business label like 'Building-1'
    confidence: float
    reasoning: str


T = TypeVar("T", bound=BaseModel)


@dataclass
class ClassifyOutcome:
    changed: bool  # at least one axis was filled
    errored: bool  # a call was attempted but the API returned nothing (failure)

    def __bool__(self) -> bool:  # back-compat: `if classify_txn(...)` still works
        return self.changed


@dataclass
class _Job:
    """What to ask the AI for one transaction (planned from its current state +
    force). Built serially (reads DB), then handed to the network step."""

    do_category: bool
    do_entity: bool
    category_payload: dict
    current_category_name: str  # used for the entity call when category isn't re-decided


@dataclass
class _Raw:
    """The raw AI decisions for one job — produced by the network step (no DB),
    then applied serially."""

    job: _Job
    category: Optional["CategoryDecision"]
    entity: Optional["EntityDecision"]
    entity_payload: Optional[dict]


# ─── Transport (the only network seam) ─────────────────────────────────────────


class Transport(Protocol):
    def call(self, system: str, payload: dict, output_model: type[T]) -> Optional[T]: ...


class AnthropicTransport:
    """Real transport. Imports the SDK lazily so the app still boots if the
    `anthropic` package isn't installed yet."""

    def __init__(self, api_key: str, model: str) -> None:
        import anthropic  # lazy — see build_classifier's ImportError handling

        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    def call(self, system: str, payload: dict, output_model: type[T]) -> Optional[T]:
        try:
            resp = self._client.messages.parse(
                model=self._model,
                max_tokens=512,
                # The system prompt (canonical categories + few-shot) is stable
                # across a batch, so cache it to cut cost on repeated calls.
                system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                messages=[{"role": "user", "content": json.dumps(payload)}],
                output_format=output_model,
            )
            return resp.parsed_output
        except Exception:  # any SDK / network / parse error → abstain (fall to sentinel)
            logger.exception("Claude API call failed; abstaining")
            return None


# ─── Context (everything the classifier needs, loaded once per batch) ──────────


@dataclass
class ClaudeContext:
    scrub: "ScrubContext"  # noqa: F821  (forward ref; imported below)
    category_names: list[str]
    name_to_id: dict[str, int]  # lowercased canonical name → id (active only)
    business: list[tuple[str, int]]  # (anonymized label 'Building-1', cost_center_id)
    few_shot: list[tuple[str, str]]  # (merchant, category name)
    uncategorized_id: int
    unassigned_personal_id: int
    needs_review_id: Optional[int]
    entity_sentinel_ids: set[int] = field(default_factory=set)


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return s or "proposed"


# ─── Classifier ────────────────────────────────────────────────────────────────


class ClaudeClassifier:
    def __init__(self, transport: Transport, ctx: ClaudeContext) -> None:
        self._t = transport
        self._ctx = ctx

    # -- prompts (cacheable; stable across a batch) --

    def _category_system(self) -> str:
        cats = ", ".join(self._ctx.category_names)
        examples = "\n".join(f"- {m} → {c}" for m, c in self._ctx.few_shot)
        return (
            "You categorize a single financial transaction for a family-office "
            "bookkeeping tool. Choose the single best category from this canonical "
            f"list, copying the name exactly:\n{cats}\n\n"
            "Only if none reasonably fit, propose a concise new category name and set "
            "is_new_category=true. Give a confidence from 0 to 1 and one short sentence "
            "of reasoning. Never include any person's name in your reasoning."
            + (f"\n\nHow this household has categorized merchants before:\n{examples}" if examples else "")
        )

    def _entity_system(self) -> str:
        opts = ", ".join(["personal", *[label for label, _ in self._ctx.business]])
        return (
            "Decide whether a transaction is a personal household expense or a "
            "business (building) expense, and if business, which building. Choose one "
            f"option exactly from: {opts}. You are NEVER told and must NEVER guess "
            "which family member — only personal-vs-business and, when business, which "
            "building. Give a confidence from 0 to 1 and one short sentence of reasoning."
        )

    # -- mapping the model's answer back to local ids --

    def _resolve_category(self, s: Session, dec: CategoryDecision) -> tuple[int, bool]:
        """Return (category_id, is_proposal). A canonical match returns its id; a
        novel category is created `is_active=false`, `proposed_by='claude_api'`."""
        key = dec.category.strip().lower()
        if not dec.is_new_category and key in self._ctx.name_to_id:
            return self._ctx.name_to_id[key], False
        # Treat as a proposal — reuse an existing (possibly inactive) row by name.
        existing = (
            s.query(Category).filter(Category.name.ilike(dec.category.strip())).first()
        )
        if existing is not None:
            return existing.id, not existing.is_active
        slug = _slugify(dec.category)
        if s.query(Category).filter_by(slug=slug).first():
            slug = f"{slug}-proposed"
        cat = Category(
            name=dec.category.strip()[:80],
            slug=slug,
            is_active=False,
            proposed_by="claude_api",
            sort_order=999,
        )
        s.add(cat)
        s.flush()
        return cat.id, True

    def _resolve_entity(self, dec: EntityDecision) -> tuple[int, str, str]:
        """Return (cost_center_id, flag, explanation)."""
        label = dec.cost_center.strip()
        if label.lower() == "personal":
            return (
                self._ctx.unassigned_personal_id,
                "yellow",
                "Claude judged this a personal expense; assign the family member.",
            )
        for blabel, cc_id in self._ctx.business:
            if blabel.lower() == label.lower():
                return cc_id, flag_for_confidence(dec.confidence), dec.reasoning
        # Couldn't map → can't even decide the side.
        target = self._ctx.needs_review_id or self._ctx.unassigned_personal_id
        return target, "red", "Claude could not determine personal vs. business."

    def _log(self, s: Session, txn: Transaction, axis: str, payload: dict, decision: BaseModel) -> None:
        s.flush()  # ensure txn.id
        s.add(
            TransactionEvent(
                transaction_id=txn.id,
                kind="claude_api",
                payload_json=json.dumps(
                    {"axis": axis, "request": payload, "response": decision.model_dump()}
                ),
            )
        )

    def _category_payload(self, txn: Transaction) -> dict:
        from app.scrub import build_category_payload

        return build_category_payload(
            merchant=txn.merchant,
            description_raw=txn.description_raw,
            amount_cents=txn.amount_cents,
            transaction_date=txn.transaction_date.isoformat(),
            currency=txn.currency,
            location_city=txn.location_city,
            location_state=txn.location_state,
            ctx=self._ctx.scrub,
        )

    def _plan(self, s: Session, txn: Transaction, *, force: bool) -> _Job:
        """Decide which axes to (re)ask the AI for, given the row's state + force.
        Reads the DB; run serially. Manual axes are never touched; by default only
        a sentinel axis is filled, while force=True re-asks any non-manual axis."""
        cat_is_sentinel = txn.category_id == self._ctx.uncategorized_id
        ent_is_sentinel = txn.cost_center_id in self._ctx.entity_sentinel_ids
        # Reimbursement-account rows (2026-11-18): the AI only fills a blank axis,
        # even on "Ask AI". Their tags come from the central classifier (a deposit
        # matched to a building by name or learned payer, "Reimbursement"), the
        # account's own rules, or a split — re-guessing those would undo
        # Reconcile-tab work. Split portions belong to their split: never touched.
        from app.ingest.central import CENTRAL_ACCOUNT_SOURCE

        if txn.source == CENTRAL_ACCOUNT_SOURCE:
            force = False
            if txn.deposit_split_id is not None:
                cat_is_sentinel = ent_is_sentinel = False
        do_category = txn.categorizer_source != "manual_user" and (force or cat_is_sentinel)
        do_entity = txn.entity_source != "manual_user" and (force or ent_is_sentinel)
        cat = s.get(Category, txn.category_id)
        return _Job(
            do_category=do_category,
            do_entity=do_entity,
            category_payload=self._category_payload(txn),
            current_category_name=cat.name if cat else "Uncategorized",
        )

    def _decide(self, job: _Job) -> _Raw:
        """Make the AI calls for one job. **Network only — no DB**, so this is safe
        to run on a worker thread (the transport/client is thread-safe and the
        context is read-only). The entity call reads the category just decided."""
        category = None
        if job.do_category:
            category = self._t.call(self._category_system(), job.category_payload, CategoryDecision)
        entity = None
        entity_payload = None
        if job.do_entity:
            resolved = category.category if category else job.current_category_name
            entity_payload = {
                **job.category_payload,
                "resolved_category": resolved,
                "cost_center_options": ["personal", *[label for label, _ in self._ctx.business]],
            }
            entity = self._t.call(self._entity_system(), entity_payload, EntityDecision)
        return _Raw(job=job, category=category, entity=entity, entity_payload=entity_payload)

    def _apply(self, s: Session, txn: Transaction, raw: _Raw) -> ClassifyOutcome:
        """Write one job's decisions to the DB (map names→ids, create proposals,
        set fields, log the audit event). **DB only — run serially.**"""
        job = raw.job
        changed = errored = False
        if job.do_category:
            if raw.category is None:
                errored = True
            else:
                cat_id, is_proposal = self._resolve_category(s, raw.category)
                txn.category_id = cat_id
                txn.category_flag = (
                    "yellow" if is_proposal else flag_for_confidence(raw.category.confidence)
                )
                txn.categorizer_source = CLAUDE_SOURCE
                txn.categorizer_ref_id = None
                txn.categorizer_confidence = raw.category.confidence
                txn.categorizer_explanation = (
                    f"Proposed a new category '{raw.category.category}' — approve it in Categories. {raw.category.reasoning}"
                    if is_proposal
                    else raw.category.reasoning
                )
                self._log(s, txn, "category", job.category_payload, raw.category)
                changed = True
        if job.do_entity:
            if raw.entity is None:
                errored = True
            else:
                cc_id, flag, expl = self._resolve_entity(raw.entity)
                txn.cost_center_id = cc_id
                txn.entity_flag = flag
                txn.entity_source = CLAUDE_SOURCE
                txn.entity_ref_id = None
                txn.entity_confidence = raw.entity.confidence
                txn.entity_explanation = expl
                self._log(s, txn, "entity", raw.entity_payload or job.category_payload, raw.entity)
                changed = True
        return ClassifyOutcome(changed=changed, errored=errored)

    def classify_txn(self, s: Session, txn: Transaction, *, force: bool = False) -> ClassifyOutcome:
        """Fill the category and/or entity axes via Claude for one row. By default
        only fills an axis that is still on a sentinel; `force=True` (the operator's
        explicit "Ask AI") re-asks any non-manual axis. Manual edits are never
        touched. Returns a ClassifyOutcome: `changed` if any axis was filled,
        `errored` if a call was attempted but the API returned nothing."""
        job = self._plan(s, txn, force=force)
        raw = self._decide(job)
        return self._apply(s, txn, raw)

    def classify_many(
        self, s: Session, txns: list[Transaction], *, force: bool = False
    ) -> dict[int, ClassifyOutcome]:
        """Classify many rows, running the slow API calls **concurrently** while
        keeping every DB touch serial (SQLCipher hands out a single connection, so
        parallel DB writes aren't safe). Plan → decide-in-parallel → apply-in-order.
        Returns {transaction_id: outcome}."""
        jobs = [(t, self._plan(s, t, force=force)) for t in txns]
        with ThreadPoolExecutor(max_workers=_BULK_CONCURRENCY) as ex:
            raws = list(ex.map(lambda pair: self._decide(pair[1]), jobs))
        return {t.id: self._apply(s, t, raw) for (t, _), raw in zip(jobs, raws)}


# ─── Construction ──────────────────────────────────────────────────────────────


def get_api_key(s: Session) -> Optional[str]:
    row = s.get(Secret, SECRET_ANTHROPIC_API_KEY)
    return row.value if row and row.value.strip() else None


def get_model(s: Session) -> str:
    row = s.get(Setting, SETTING_CLAUDE_MODEL)
    return row.value if row and row.value.strip() else DEFAULT_CLAUDE_MODEL


def build_context(s: Session) -> ClaudeContext:
    from app.scrub import ScrubContext

    family_names = [
        c.name
        for c in s.query(CostCenter).filter_by(kind="personal", is_active=True).all()
        if not c.is_sentinel
    ]
    account_identifiers = []
    business: list[tuple[str, int]] = []
    name_to_id: dict[str, int] = {}
    category_names: list[str] = []

    from app.models import Account

    account_identifiers = [a.display_name for a in s.query(Account).all() if a.display_name]

    businesses = [
        cc
        for cc in s.query(CostCenter).filter_by(kind="business", is_active=True).order_by(CostCenter.id).all()
        if not cc.is_sentinel
    ]
    for i, cc in enumerate(businesses):
        business.append((f"Building-{i + 1}", cc.id))

    for cat in s.query(Category).filter_by(is_active=True).order_by(Category.sort_order).all():
        if not cat.is_sentinel:
            category_names.append(cat.name)
            name_to_id[cat.name.strip().lower()] = cat.id

    few_shot: list[tuple[str, str]] = []
    for m in (
        s.query(LearnedVendorMap).order_by(LearnedVendorMap.occurrence_count.desc()).limit(_MAX_FEW_SHOT).all()
    ):
        cat = s.get(Category, m.category_id)
        if cat:
            few_shot.append((m.merchant_normalized, cat.name))

    def _cc_id(slug: str) -> Optional[int]:
        cc = s.query(CostCenter).filter_by(slug=slug).first()
        return cc.id if cc else None

    uncategorized = s.query(Category).filter_by(slug=_UNCATEGORIZED_SLUG).first()
    entity_sentinel_ids = {cid for cid in (_cc_id(slug) for slug in _ENTITY_SENTINEL_SLUGS) if cid}

    return ClaudeContext(
        scrub=ScrubContext(family_names=family_names, account_identifiers=account_identifiers),
        category_names=category_names,
        name_to_id=name_to_id,
        business=business,
        few_shot=few_shot,
        uncategorized_id=uncategorized.id if uncategorized else -1,
        unassigned_personal_id=_cc_id("unassigned-personal") or -1,
        needs_review_id=_cc_id("needs-review"),
        entity_sentinel_ids=entity_sentinel_ids,
    )


def build_classifier(s: Session) -> Optional[ClaudeClassifier]:
    """Build a classifier from the stored key + model, or return None (no key, or
    the SDK isn't installed) so callers fall back to sentinel behavior."""
    key = get_api_key(s)
    if not key:
        return None
    try:
        transport = AnthropicTransport(key, get_model(s))
    except ImportError:
        logger.warning("anthropic SDK not installed; Claude fallback disabled. Run `make setup`.")
        return None
    return ClaudeClassifier(transport, build_context(s))
