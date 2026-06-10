// Rules UI — recurring expectations + one-off rules (slice 1A.5, §5).
//
// Three surfaces in one panel:
//   - Flat view: every rule, with its match count, edit/delete, and the two
//     primary actions ("+ New rule", "Re-run rules").
//   - "Create rule" picker: three labeled cards. Recurring + One-off open a
//     kind-specific form; Location-based is shown but disabled (it needs the
//     location parser built in slice 1A.7).
//   - The kind-specific form (§5.2.A / §5.2.B).
//
// Every edit goes through the rules API; "Re-run rules" re-applies the cascade
// to all transactions (manual edits are preserved server-side).

import { useEffect, useState } from "react";
import {
  api,
  centsToDollars,
  dollarsToCents,
  type Account,
  type Category,
  type CostCenter,
  type LearnedMapEntry,
  type Rule,
  type RuleInput,
  type RuleKind,
  type VendorMode,
} from "../api";

type Screen =
  | { name: "list" }
  | { name: "picker" }
  | { name: "form"; kind: RuleKind; rule?: Rule };

const KIND_LABEL: Record<RuleKind, string> = {
  recurring_expectation: "Recurring",
  one_off_rule: "One-off",
};

export function RulesPanel({ active = true }: { active?: boolean }) {
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [learned, setLearned] = useState<LearnedMapEntry[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [screen, setScreen] = useState<Screen>({ name: "list" });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function reloadRules() {
    const [rs, lm] = await Promise.all([api.listRules(), api.listLearnedMap()]);
    setRules(rs);
    setLearned(lm);
  }

  // Load (and refresh) whenever the panel becomes the active tab. The component
  // stays mounted while you're on other tabs, so an in-progress rule in the
  // form below is preserved; only the reference data (rules, categories, cost
  // centers, accounts) is re-fetched so the dropdowns stay current.
  useEffect(() => {
    if (!active) return;
    Promise.all([
      api.listRules(),
      api.listLearnedMap(),
      api.listCategories({ only_active: true }),
      api.listCostCenters({ only_active: true }),
      api.listAccounts({ only_active: true }),
    ])
      .then(([rs, lm, cats, ccs, accts]) => {
        setRules(rs);
        setLearned(lm);
        setCategories(cats);
        setCostCenters(ccs);
        setAccounts(accts);
      })
      .catch((e: Error) => setError(e.message));
  }, [active]);

  async function reRun() {
    setBusy(true);
    setError(null);
    try {
      const r = await api.recategorize();
      await reloadRules(); // refresh the "Tagged" match counts
      setNotice(
        `Re-ran rules: ${r.updated} of ${r.total} transaction(s) updated. Check the Workspace.`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function remove(rule: Rule) {
    if (!window.confirm(`Delete rule "${rule.name}"? Transactions it tagged keep their tags.`))
      return;
    setError(null);
    try {
      await api.deleteRule(rule.id);
      await reloadRules();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function editLearned(id: number, categoryId: number) {
    setError(null);
    try {
      await api.patchLearnedMap(id, categoryId);
      await reloadRules();
      setNotice("Updated learned category and re-applied it to that merchant's transactions.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function forgetLearned(l: LearnedMapEntry) {
    if (
      !window.confirm(
        `Forget the learned category for "${l.merchant_normalized}"?\n\nIts transactions will be re-evaluated by your rules (or fall back to needing a category).`,
      )
    )
      return;
    setError(null);
    try {
      const r = await api.deleteLearnedMap(l.id);
      await reloadRules();
      setNotice(`Forgot "${l.merchant_normalized}" — ${r.recategorized} transaction(s) re-evaluated.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (rules === null) {
    return (
      <div className="panel">
        <p>Loading…</p>
      </div>
    );
  }

  if (screen.name === "picker") {
    return (
      <RulePicker
        onPick={(kind) => setScreen({ name: "form", kind })}
        onCancel={() => setScreen({ name: "list" })}
      />
    );
  }

  if (screen.name === "form") {
    return (
      <RuleForm
        kind={screen.kind}
        rule={screen.rule}
        categories={categories}
        costCenters={costCenters}
        accounts={accounts}
        onCancel={() => setScreen({ name: "list" })}
        onSaved={async () => {
          setScreen({ name: "list" });
          // Auto-apply the new/edited rule to existing transactions.
          try {
            const r = await api.recategorize();
            await reloadRules();
            setNotice(
              `Rule saved and applied — ${r.updated} of ${r.total} transaction(s) updated. Check the Workspace.`,
            );
          } catch (e) {
            await reloadRules();
            setError(e instanceof Error ? e.message : String(e));
          }
        }}
      />
    );
  }

  return (
    <div className="panel rules-panel">
      <div className="rules-header">
        <h2>Rules</h2>
        <div className="rules-actions">
          <button onClick={() => setScreen({ name: "picker" })}>+ New rule</button>
          <button className="ghost" onClick={reRun} disabled={busy}>
            {busy ? "Re-running…" : "Re-run rules"}
          </button>
        </div>
      </div>
      <p className="panel-help">
        Rules auto-tag matching transactions so you don't have to. <strong>Recurring</strong>{" "}
        bills also expect a charge on a schedule; <strong>one-off</strong> rules are a fixed
        pattern. After adding or editing a rule, click <strong>Re-run rules</strong> to apply it
        to transactions you've already imported (your manual edits are never overwritten).
      </p>

      {notice && (
        <div className="rules-notice" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
      {error && <div className="panel-error">{error}</div>}

      <h3 className="rules-subhead">Your rules</h3>
      {rules.length === 0 ? (
        <p className="muted">No rules yet. Click “+ New rule” to create one.</p>
      ) : (
        <table className="ctable">
          <thead>
            <tr>
              <th>Name</th>
              <th>Kind</th>
              <th>Category</th>
              <th>Cost center</th>
              <th>Match</th>
              <th>Tagged</th>
              <th>Status</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rules.map((r) => (
              <tr key={r.id} className={!r.is_active ? "inactive" : undefined}>
                <td>{r.name}</td>
                <td>
                  <span className="badge">{KIND_LABEL[r.kind]}</span>
                </td>
                <td>{r.category_name ?? "—"}</td>
                <td>{r.cost_center_name ?? "—"}</td>
                <td className="muted">
                  {r.vendor_mode}: <code>{r.vendor_pattern}</code>
                </td>
                <td>{r.match_count}</td>
                <td className="status">{r.is_active ? "Active" : "Inactive"}</td>
                <td className="actions">
                  <button
                    className="ghost"
                    onClick={() => setScreen({ name: "form", kind: r.kind, rule: r })}
                  >
                    Edit
                  </button>
                  <button className="ghost danger" onClick={() => remove(r)}>
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <div className="learned-section">
        <h3 className="rules-subhead">Learned from your confirmations</h3>
        <p className="panel-help">
          Categories the system inferred from what you've confirmed (the <strong>category</strong>{" "}
          axis only — cost centers come from rules/card defaults). <strong>Tentative</strong> after
          one or two confirmations, <strong>confident</strong> once you've confirmed a few. Change
          the category or forget an entry; it re-applies to that merchant's transactions.
        </p>
        {learned.length === 0 ? (
          <p className="muted">
            Nothing learned yet — confirm a few transactions and they'll appear here.
          </p>
        ) : (
          <table className="ctable">
            <thead>
              <tr>
                <th>Merchant</th>
                <th>Category</th>
                <th>Status</th>
                <th>Confirmed</th>
                <th>Tagged</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {learned.map((l) => (
                <tr key={l.id}>
                  <td>{l.merchant_normalized}</td>
                  <td>
                    <select
                      value={l.category_id}
                      onChange={(e) => editLearned(l.id, Number(e.target.value))}
                    >
                      {categories.map((c) => (
                        <option key={c.id} value={c.id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <span className={`flag-pill flag-${l.flag}`} />{" "}
                    {l.flag === "green" ? "Confident" : "Tentative"}
                  </td>
                  <td>{l.occurrence_count}×</td>
                  <td>{l.match_count}</td>
                  <td className="actions">
                    <button className="ghost danger" onClick={() => forgetLearned(l)}>
                      Forget
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

// ─── Create-rule picker ─────────────────────────────────────────────────────────

function RulePicker({
  onPick,
  onCancel,
}: {
  onPick: (kind: RuleKind) => void;
  onCancel: () => void;
}) {
  return (
    <div className="panel rules-panel">
      <div className="rules-header">
        <h2>New rule</h2>
        <button className="ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>
      <div className="rule-cards">
        <button className="rule-card" onClick={() => onPick("recurring_expectation")}>
          <h3>Recurring bill</h3>
          <p>
            A regular charge that should appear on a schedule (e.g. “PG&amp;E electric, ~$200 around
            the 8th → Utilities, Building 1”). Auto-tags matches and will flag a missing bill later.
          </p>
        </button>
        <button className="rule-card" onClick={() => onPick("one_off_rule")}>
          <h3>One-off rule</h3>
          <p>
            A fixed pattern that should always tag a certain way (e.g. “Whole Foods → Groceries,
            Joint”).
          </p>
        </button>
        <button className="rule-card disabled" disabled title="Arrives in a later step (1A.7)">
          <h3>Location-based rule</h3>
          <p>
            Attribute by where a charge happened (e.g. “anything in NYC → Curtis”). Coming in a
            later step.
          </p>
        </button>
      </div>
    </div>
  );
}

// ─── Kind-specific form ─────────────────────────────────────────────────────────

function RuleForm({
  kind,
  rule,
  categories,
  costCenters,
  accounts,
  onCancel,
  onSaved,
}: {
  kind: RuleKind;
  rule?: Rule;
  categories: Category[];
  costCenters: CostCenter[];
  accounts: Account[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const recurring = kind === "recurring_expectation";
  const [name, setName] = useState(rule?.name ?? "");
  const [categoryId, setCategoryId] = useState(rule ? String(rule.category_id) : "");
  const [costCenterId, setCostCenterId] = useState(rule ? String(rule.cost_center_id) : "");
  const [vendorMode, setVendorMode] = useState<VendorMode>(rule?.vendor_mode ?? "substring");
  const [vendorPattern, setVendorPattern] = useState(rule?.vendor_pattern ?? "");
  const [amountMin, setAmountMin] = useState(centsToDollars(rule?.amount_min_cents ?? null));
  const [amountMax, setAmountMax] = useState(centsToDollars(rule?.amount_max_cents ?? null));
  const [accountIds, setAccountIds] = useState<number[]>(rule?.account_ids ?? []);
  const [isActive, setIsActive] = useState(rule?.is_active ?? true);
  const [notes, setNotes] = useState(rule?.notes ?? "");
  // recurring-only
  const [frequency, setFrequency] = useState(rule?.frequency ?? "monthly");
  const [expectedDay, setExpectedDay] = useState(rule?.expected_day ? String(rule.expected_day) : "");
  const [toleranceDays, setToleranceDays] = useState(
    rule?.tolerance_days != null ? String(rule.tolerance_days) : "7",
  );
  const [expectedCardId, setExpectedCardId] = useState(
    rule?.expected_card_id ? String(rule.expected_card_id) : "",
  );
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  // At least one axis must be set; name + vendor pattern are always required.
  const valid = Boolean(name.trim() && vendorPattern.trim() && (categoryId || costCenterId));
  const selectedCc = costCenters.find((c) => c.id === Number(costCenterId));

  function toggleAccount(id: number) {
    setAccountIds((ids) => (ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]));
  }

  async function save() {
    if (!valid) return;
    setSaving(true);
    setError(null);
    const body: RuleInput = {
      name: name.trim(),
      category_id: categoryId ? Number(categoryId) : null,
      cost_center_id: costCenterId ? Number(costCenterId) : null,
      vendor_mode: vendorMode,
      vendor_pattern: vendorPattern.trim(),
      amount_min_cents: amountMin ? dollarsToCents(amountMin) : null,
      amount_max_cents: amountMax ? dollarsToCents(amountMax) : null,
      account_ids: accountIds,
      is_active: isActive,
      notes: notes.trim() || null,
    };
    if (recurring) {
      body.frequency = frequency;
      body.expected_day = expectedDay ? Number(expectedDay) : null;
      body.tolerance_days = toleranceDays ? Number(toleranceDays) : null;
      body.expected_card_id = expectedCardId ? Number(expectedCardId) : null;
    }
    try {
      if (rule) await api.patchRule(rule.id, body);
      else await api.createRule({ kind, ...body });
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="panel rules-panel">
      <div className="rules-header">
        <h2>
          {rule ? "Edit" : "New"} {recurring ? "recurring bill" : "one-off rule"}
        </h2>
        <button className="ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>

      <div className="rule-form">
        <label className="rf-field">
          <span>
            Name <span className="req">*</span>
          </span>
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. PG&E electric" />
        </label>

        <p className="rf-hint">
          Set a <strong>category</strong>, a <strong>cost center</strong>, or both — at least one is
          required. Leave one as “none” to tag that axis but let yourself decide the other.
        </p>
        <div className="rf-row">
          <label className="rf-field">
            <span>Category</span>
            <select value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
              <option value="">— none —</option>
              {categories.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
          <label className="rf-field">
            <span>
              Cost center{" "}
              {selectedCc && (
                <em className="badge">{selectedCc.kind === "business" ? "Business" : "Personal"}</em>
              )}
            </span>
            <select value={costCenterId} onChange={(e) => setCostCenterId(e.target.value)}>
              <option value="">— none —</option>
              {costCenters.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name}
                </option>
              ))}
            </select>
          </label>
        </div>

        <fieldset className="rf-group">
          <legend>Match when the vendor…</legend>
          <div className="rf-row">
            <label className="rf-field">
              <span>Mode</span>
              <select value={vendorMode} onChange={(e) => setVendorMode(e.target.value as VendorMode)}>
                <option value="substring">contains</option>
                <option value="exact">is exactly</option>
                <option value="regex">matches regex</option>
              </select>
            </label>
            <label className="rf-field grow">
              <span>
                Pattern <span className="req">*</span>
              </span>
              <input
                value={vendorPattern}
                onChange={(e) => setVendorPattern(e.target.value)}
                placeholder="e.g. PG&E"
              />
            </label>
          </div>
          <div className="rf-row">
            <label className="rf-field">
              <span>Amount ≥ $ (optional)</span>
              <input value={amountMin} onChange={(e) => setAmountMin(e.target.value)} inputMode="decimal" placeholder="min" />
            </label>
            <label className="rf-field">
              <span>Amount ≤ $ (optional)</span>
              <input value={amountMax} onChange={(e) => setAmountMax(e.target.value)} inputMode="decimal" placeholder="max" />
            </label>
          </div>
          {accounts.length > 0 && (
            <div className="rf-field">
              <span>Only on these cards (optional — leave all unchecked for any)</span>
              <div className="rf-accounts">
                {accounts.map((a) => (
                  <label key={a.id} className="rf-check">
                    <input
                      type="checkbox"
                      checked={accountIds.includes(a.id)}
                      onChange={() => toggleAccount(a.id)}
                    />
                    {a.display_name}
                    {a.last4 ? ` ••${a.last4}` : ""}
                  </label>
                ))}
              </div>
            </div>
          )}
        </fieldset>

        {recurring && (
          <fieldset className="rf-group">
            <legend>Schedule</legend>
            <div className="rf-row">
              <label className="rf-field">
                <span>Frequency</span>
                <select value={frequency} onChange={(e) => setFrequency(e.target.value)}>
                  <option value="monthly">Monthly</option>
                  <option value="quarterly">Quarterly</option>
                  <option value="annual">Annual</option>
                  <option value="custom">Custom</option>
                </select>
              </label>
              <label className="rf-field">
                <span>Around day of period</span>
                <input value={expectedDay} onChange={(e) => setExpectedDay(e.target.value)} inputMode="numeric" placeholder="e.g. 8" />
              </label>
              <label className="rf-field">
                <span>± days tolerance</span>
                <input value={toleranceDays} onChange={(e) => setToleranceDays(e.target.value)} inputMode="numeric" />
              </label>
            </div>
            <label className="rf-field">
              <span>Usually on card (optional)</span>
              <select value={expectedCardId} onChange={(e) => setExpectedCardId(e.target.value)}>
                <option value="">Any card</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.display_name}
                    {a.last4 ? ` ••${a.last4}` : ""}
                  </option>
                ))}
              </select>
            </label>
          </fieldset>
        )}

        <label className="rf-field">
          <span>Notes (optional)</span>
          <textarea value={notes} onChange={(e) => setNotes(e.target.value)} rows={2} />
        </label>

        <label className="rf-check">
          <input type="checkbox" checked={isActive} onChange={(e) => setIsActive(e.target.checked)} />
          Active
        </label>

        {error && <div className="panel-error">{error}</div>}

        <div className="rf-actions">
          <button className="ghost" onClick={onCancel}>
            Cancel
          </button>
          <button onClick={save} disabled={!valid || saving}>
            {saving ? "Saving…" : rule ? "Save changes" : "Create rule"}
          </button>
        </div>
      </div>
    </div>
  );
}
