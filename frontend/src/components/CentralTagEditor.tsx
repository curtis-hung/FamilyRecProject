// Tag one reimbursement-account row that ISN'T a reimbursement (decision
// 2026-10-07): a card payment, a transfer between the family's own accounts,
// interest, or a real personal / building payment. Opens as an expanded row
// under the clicked row on the Reconcile tab (deposits queue and "Money out to
// review").
//
// Saving tags the row through the normal manual override, and — optionally —
// creates a rule scoped to the reimbursement account and re-runs rules, so every
// matching row (now and in future imports) is tagged the same way. Rules apply
// to this account only when they name it, so card rules never catch card
// payments here.

import { useEffect, useMemo, useState } from "react";
import {
  api,
  formatCents,
  type Category,
  type CostCenter,
  type Transaction,
  type UnmatchedDeposit,
} from "../api";

// A rule pattern from a bank description: the leading words, up to the first
// token carrying an id, date, amount or "DES:"-style field ("CITI AUTOPAY
// DES:PAYMENT ID:XXXX" → "CITI AUTOPAY"). Always editable before saving.
export function suggestPattern(description: string): string {
  const tokens = description.trim().split(/\s+/);
  const words: string[] = [];
  for (const tok of tokens) {
    if (/[:#\d]/.test(tok) || words.length >= 5) break;
    words.push(tok);
  }
  return (words.length ? words : tokens.slice(0, 1)).join(" ");
}

// Same test as a "substring" rule in the backend categorizer.
function ruleMatches(pattern: string, merchant: string | null, description: string): boolean {
  const p = pattern.trim().toLowerCase();
  return p !== "" && `${merchant ?? ""} ${description}`.toLowerCase().includes(p);
}

// The editable rule pattern for a reimbursement-account rule, with what it would
// catch across the account — and a warning when it would re-tag deposits already
// matched to a building. Checked per tag, as the backend applies them: a
// building move needs only that deposit's building to be automatic, a category
// change only its category (a hand-set category doesn't lock the building).
// `targetCostCenterId` / `targetCategoryId` are what the rule sets (null = that
// tag isn't set by the rule); `categories` supplies each one's "In totals"
// setting. The headline counts distinct deposits; owner moves and deposits that
// would stop counting in any building's balance are reported independently (one
// deposit can be both). Shared by the Reconcile tab's editor and the Why panel.
export function RulePatternReach({
  accountRows,
  pattern,
  onPattern,
  excludeId,
  targetCostCenterId,
  targetCategoryId,
  categories,
}: {
  accountRows: Transaction[] | null;
  pattern: string;
  onPattern: (p: string) => void;
  excludeId: number;
  targetCostCenterId: number | null;
  targetCategoryId: number | null;
  categories: Category[];
}) {
  const reach = useMemo(() => {
    if (!accountRows) return null;
    const excluded = new Set(categories.filter((c) => c.exclude_from_totals).map((c) => c.id));
    const hits = accountRows.filter((t) => ruleMatches(pattern, t.merchant, t.description_raw));
    const onBuilding = hits.filter(
      (t) => t.id !== excludeId && t.amount_cents > 0 && t.cost_center_kind === "business",
    );
    const moves = (t: Transaction) =>
      targetCostCenterId != null &&
      t.cost_center_id !== targetCostCenterId &&
      t.entity_source !== "manual_user";
    const recategorizes = (t: Transaction) =>
      targetCategoryId != null &&
      t.category_id !== targetCategoryId &&
      t.categorizer_source !== "manual_user";
    // Counted in a building's balance now, but not after the rule.
    const leavesTotals = (t: Transaction) =>
      !excluded.has(t.category_id) && recategorizes(t) && excluded.has(targetCategoryId as number);
    const affected = onBuilding.filter((t) => moves(t) || recategorizes(t));
    const moved = onBuilding.filter(moves).length;
    const dropped = onBuilding.filter(leavesTotals).length;
    const otherRecat = onBuilding.filter((t) => recategorizes(t) && !leavesTotals(t)).length;
    return { total: hits.length, affected: affected.length, moved, dropped, otherRecat };
  }, [accountRows, pattern, excludeId, targetCostCenterId, targetCategoryId, categories]);

  const effects: string[] = [];
  if (reach) {
    const n = (k: number) => `${k} deposit${k === 1 ? "" : "s"}`;
    if (reach.moved > 0) effects.push(`move ${n(reach.moved)} to a different owner`);
    if (reach.dropped > 0)
      effects.push(`take ${n(reach.dropped)} out of every building's balance (a category left out of totals)`);
    if (reach.otherRecat > 0) effects.push(`change the category of ${n(reach.otherRecat)}`);
  }

  return (
    <div className="tag-rule">
      <input
        value={pattern}
        onChange={(e) => onPattern(e.target.value)}
        maxLength={200}
        aria-label="Rule pattern"
      />
      <span className="muted">
        {reach === null
          ? "Counting…"
          : `matches ${reach.total} row${reach.total === 1 ? "" : "s"} on this account (now and in future imports)`}
      </span>
      {reach !== null && reach.affected > 0 && (
        <div className="sign-warning">
          ⚠️ It also matches {reach.affected} deposit{reach.affected === 1 ? "" : "s"} already
          matched to a building. The rule would {effects.join("; ")}. Make the pattern more
          specific.
        </div>
      )}
    </div>
  );
}

export function CentralTagEditor({
  row,
  centralId,
  direction,
  onCancel,
  onDone,
}: {
  row: UnmatchedDeposit;
  centralId: number;
  direction: "in" | "out";
  onCancel: () => void;
  onDone: (message: string) => void;
}) {
  const [categories, setCategories] = useState<Category[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [accountRows, setAccountRows] = useState<Transaction[] | null>(null);
  const [categoryId, setCategoryId] = useState<number | null>(null);
  const [costCenterId, setCostCenterId] = useState<number | null>(null);
  const [makeRule, setMakeRule] = useState(true);
  const [pattern, setPattern] = useState(() => suggestPattern(row.description_raw));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      api.listCategories({ only_active: true }),
      api.listCostCenters({ only_active: true }),
      api.listTransactions({ flag: "all", account_id: centralId, limit: 5000 }),
    ])
      .then(([cats, ccs, txns]) => {
        setCategories(cats);
        const real = ccs.filter((c) => !c.is_sentinel);
        setCostCenters(real);
        setAccountRows(txns.rows);
        // Sensible starting guesses; both are just defaults in the pickers.
        const left = cats.filter((c) => c.exclude_from_totals);
        const interest = /interest/i.test(row.description_raw)
          ? left.find((c) => /interest/i.test(c.name))
          : undefined;
        const transfer = left.find((c) => /transfer/i.test(c.name));
        setCategoryId((interest ?? transfer ?? left[0] ?? cats[0])?.id ?? null);
        setCostCenterId((real.find((c) => c.slug === "joint") ?? real[0])?.id ?? null);
      })
      .catch((e: Error) => setError(e.message));
  }, [centralId, row.description_raw]);

  const category = categories.find((c) => c.id === categoryId);
  const who = costCenters.find((c) => c.id === costCenterId);

  async function save() {
    if (categoryId == null || costCenterId == null || !category || !who) return;
    setBusy(true);
    setError(null);
    try {
      await api.overrideTransaction(row.id, {
        category_id: categoryId,
        cost_center_id: costCenterId,
      });
      if (makeRule && pattern.trim()) {
        const rule = await api.createRule({
          kind: "one_off_rule",
          name: `${pattern.trim()} → ${category.name}, ${who.name}`.slice(0, 120),
          vendor_mode: "substring",
          vendor_pattern: pattern.trim(),
          account_ids: [centralId],
          category_id: categoryId,
          cost_center_id: costCenterId,
          notes: "Created from the Reconcile tab (reimbursement account).",
        });
        const res = await api.applyRule(rule.id);
        onDone(
          `Tagged as ${category.name}, ${who.name}. Rule "${pattern.trim()}" created — ` +
            `${res.updated} more row${res.updated === 1 ? "" : "s"} updated.`,
        );
      } else {
        onDone(`Tagged as ${category.name}, ${who.name}.`);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  const people = costCenters.filter((c) => c.kind === "personal");
  const buildings = costCenters.filter((c) => c.kind === "business");
  const noun = direction === "in" ? "deposit" : "payment";

  return (
    <div className="split-editor central-tag-editor">
      <h3>
        What is this {formatCents(Math.abs(row.amount_cents))} {noun}?
      </h3>
      <p className="panel-help">
        {row.description_raw}. Card payments, transfers between the family's own accounts and
        interest go in a category that's <strong>left out of totals</strong> (e.g. Transfer, Joint),
        so they never count as spending or in a building's balance.
        {direction === "out" &&
          " A real expense paid from this account can be tagged to a person, or to a building (it then counts as a charge the building owes)."}
      </p>
      {error && <div className="panel-error">{error}</div>}

      <div className="tag-fields">
        <label>
          <span>Category</span>
          <select
            value={categoryId ?? ""}
            onChange={(e) => setCategoryId(Number(e.target.value))}
          >
            {categories.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
                {c.exclude_from_totals ? " (left out of totals)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Belongs to</span>
          <select
            value={costCenterId ?? ""}
            onChange={(e) => setCostCenterId(Number(e.target.value))}
          >
            <optgroup label="People">
              {people.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </optgroup>
            <optgroup label="Buildings">
              {buildings.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </optgroup>
          </select>
        </label>
      </div>
      {category && who && (
        <p className="muted tag-effect">
          {category.exclude_from_totals
            ? "Won't count in any total."
            : who.kind === "business"
              ? `Counts in ${who.name}'s balance${direction === "out" ? " as a charge it owes" : ""}.`
              : `Counts as ${who.name}'s ${category.name} spending.`}
        </p>
      )}

      <label className="save-mapping">
        <input type="checkbox" checked={makeRule} onChange={(e) => setMakeRule(e.target.checked)} />
        Make a rule: tag every reimbursement-account row containing
      </label>
      {makeRule && (
        <RulePatternReach
          accountRows={accountRows}
          pattern={pattern}
          onPattern={setPattern}
          excludeId={row.id}
          targetCostCenterId={costCenterId}
          targetCategoryId={categoryId}
          categories={categories}
        />
      )}

      <div className="split-summary">
        <span />
        <div className="mapping-actions">
          <button className="ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button
            onClick={save}
            disabled={busy || categoryId == null || costCenterId == null || (makeRule && !pattern.trim())}
          >
            {busy ? "Saving…" : makeRule ? "Tag + make rule" : "Tag"}
          </button>
        </div>
      </div>
    </div>
  );
}
