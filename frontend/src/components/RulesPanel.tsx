// Rules UI — recurring expectations + one-off rules + location rules (§5).
//
// Surfaces in one panel:
//   - Flat lists: "Your rules" (recurring + one-off), "Location rules"
//     (geography, slice 1A.8), and "Learned from your confirmations" (the
//     vendor map) — each with match counts and edit/delete.
//   - "Create rule" picker: three labeled cards. Recurring + One-off open the
//     vendor-grammar form; Location-based opens the geography form (§5.2.C).
//
// Every edit goes through its API; "Re-run rules" re-applies the cascade to all
// transactions (manual edits are preserved server-side).

import { useEffect, useMemo, useState } from "react";
import { DragHandle, type DragProps, SortableList, SortableRow } from "./common/SortableList";
import { askConfirm } from "./common/confirm";
import {
  api,
  centsToDollars,
  dollarsToCents,
  formatCents,
  type Account,
  type Category,
  type CostCenter,
  type GeoRule,
  type GeoRuleInput,
  type LearnedMapEntry,
  type Rule,
  type RuleInput,
  type RuleKind,
  type RulePreview,
  type VendorMode,
} from "../api";

type Screen =
  | { name: "list" }
  | { name: "picker" }
  | { name: "form"; kind: RuleKind; rule?: Rule }
  | { name: "geoform"; rule?: GeoRule };

const KIND_LABEL: Record<RuleKind, string> = {
  recurring_expectation: "Recurring",
  one_off_rule: "One-off",
};

export function RulesPanel({ active = true }: { active?: boolean }) {
  const [rules, setRules] = useState<Rule[] | null>(null);
  const [geoRules, setGeoRules] = useState<GeoRule[]>([]);
  const [learned, setLearned] = useState<LearnedMapEntry[]>([]);
  const [categories, setCategories] = useState<Category[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [screen, setScreen] = useState<Screen>({ name: "list" });
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<"rules" | "location" | "learned">("rules");
  const [rulesSearch, setRulesSearch] = useState("");
  const [geoSearch, setGeoSearch] = useState("");
  const [learnedSearch, setLearnedSearch] = useState("");

  // Per-section client-side search. When a search is active, drag-reorder is
  // paused for that section (reordering a filtered subset would scramble the
  // saved order of the rows you can't see).
  const rulesFiltered = useMemo(() => {
    const q = rulesSearch.trim().toLowerCase();
    const all = rules ?? [];
    if (!q) return all;
    return all.filter((r) =>
      [r.name, KIND_LABEL[r.kind], r.category_name, r.cost_center_name, r.vendor_pattern].some(
        (f) => (f ?? "").toLowerCase().includes(q),
      ),
    );
  }, [rules, rulesSearch]);
  const geoFiltered = useMemo(() => {
    const q = geoSearch.trim().toLowerCase();
    if (!q) return geoRules;
    return geoRules.filter((g) =>
      [g.name, g.match_city, g.match_state, g.match_category_name, g.cost_center_name, ...g.match_city_variants].some(
        (f) => (f ?? "").toLowerCase().includes(q),
      ),
    );
  }, [geoRules, geoSearch]);
  const learnedFiltered = useMemo(() => {
    const q = learnedSearch.trim().toLowerCase();
    if (!q) return learned;
    return learned.filter((l) =>
      [l.merchant_normalized, l.category_name].some((f) => (f ?? "").toLowerCase().includes(q)),
    );
  }, [learned, learnedSearch]);

  async function reloadRules() {
    const [rs, gs, lm] = await Promise.all([
      api.listRules(),
      api.listGeoRules(),
      api.listLearnedMap(),
    ]);
    setRules(rs);
    setGeoRules(gs);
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
      api.listGeoRules(),
      api.listLearnedMap(),
      api.listCategories({ only_active: true }),
      api.listCostCenters({ only_active: true }),
      api.listAccounts({ only_active: true }),
      // The reimbursement account too: it only uses rules that name it
      // (decision 2026-10-07), so it must be pickable here.
      api.getCentralAccount().catch(() => null),
    ])
      .then(([rs, gs, lm, cats, ccs, accts, central]) => {
        setRules(rs);
        setGeoRules(gs);
        setLearned(lm);
        setCategories(cats);
        setCostCenters(ccs);
        setAccounts(central ? [...accts, central] : accts);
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
    const ok = await askConfirm({
      title: `Delete rule "${rule.name}"?`,
      message: "Transactions it tagged keep their tags.",
      confirmLabel: "Delete rule",
      danger: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await api.deleteRule(rule.id);
      await reloadRules();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function removeGeo(rule: GeoRule) {
    const label = rule.name || rule.match_city || rule.match_state || "this location rule";
    const ok = await askConfirm({
      title: `Delete "${label}"?`,
      message: "Transactions it tagged keep their cost center.",
      confirmLabel: "Delete rule",
      danger: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await api.deleteGeoRule(rule.id);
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
    const ok = await askConfirm({
      title: `Forget the learned category for "${l.merchant_normalized}"?`,
      message: "Its transactions are re-evaluated by your rules (or fall back to needing a category).",
      confirmLabel: "Forget",
      danger: true,
    });
    if (!ok) return;
    setError(null);
    try {
      const r = await api.deleteLearnedMap(l.id);
      await reloadRules();
      setNotice(`Forgot "${l.merchant_normalized}" — ${r.recategorized} transaction(s) re-evaluated.`);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function handleReorderRules(newIds: number[]) {
    if (!rules) return;
    const prev = rules;
    const byId = new Map(rules.map((r) => [r.id, r]));
    setRules(newIds.map((id) => byId.get(id)!));
    try {
      setRules(await api.reorderRules(newIds));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setRules(prev);
    }
  }
  async function handleReorderGeo(newIds: number[]) {
    const prev = geoRules;
    const byId = new Map(geoRules.map((g) => [g.id, g]));
    setGeoRules(newIds.map((id) => byId.get(id)!));
    try {
      setGeoRules(await api.reorderGeoRules(newIds));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setGeoRules(prev);
    }
  }
  async function handleReorderLearned(newIds: number[]) {
    const prev = learned;
    const byId = new Map(learned.map((l) => [l.id, l]));
    setLearned(newIds.map((id) => byId.get(id)!));
    try {
      setLearned(await api.reorderLearnedMap(newIds));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setLearned(prev);
    }
  }

  // Row renderers, shared by the drag and search branches of each section.
  const dragCell = (drag?: DragProps) => (
    <td className="drag-cell">
      {drag ? (
        <DragHandle {...drag.handleProps} />
      ) : (
        <span className="drag-ph" aria-hidden>
          ⋮⋮
        </span>
      )}
    </td>
  );
  const ruleTr = (r: Rule, drag?: DragProps) => (
    <tr key={r.id} ref={drag?.setNodeRef} style={drag?.style} className={!r.is_active ? "inactive" : undefined}>
      {dragCell(drag)}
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
        <button className="ghost" onClick={() => setScreen({ name: "form", kind: r.kind, rule: r })}>
          Edit
        </button>
        <button className="ghost danger" onClick={() => remove(r)}>
          Delete
        </button>
      </td>
    </tr>
  );
  const geoTr = (g: GeoRule, drag?: DragProps) => (
    <tr key={g.id} ref={drag?.setNodeRef} style={drag?.style} className={!g.is_active ? "inactive" : undefined}>
      {dragCell(drag)}
      <td>{g.name ?? "—"}</td>
      <td className="muted">
        {[g.match_city, g.match_state].filter(Boolean).join(", ") || "—"}
        {g.match_city_variants.length > 0 && <span className="muted"> (+{g.match_city_variants.length})</span>}
      </td>
      <td>{g.match_category_name ?? "any"}</td>
      <td>{g.cost_center_name ?? "—"}</td>
      <td>{g.priority}</td>
      <td>{g.match_count}</td>
      <td className="status">{g.is_active ? "Active" : "Inactive"}</td>
      <td className="actions">
        <button className="ghost" onClick={() => setScreen({ name: "geoform", rule: g })}>
          Edit
        </button>
        <button className="ghost danger" onClick={() => removeGeo(g)}>
          Delete
        </button>
      </td>
    </tr>
  );
  const learnedTr = (l: LearnedMapEntry, drag?: DragProps) => (
    <tr key={l.id} ref={drag?.setNodeRef} style={drag?.style}>
      {dragCell(drag)}
      <td>{l.merchant_normalized}</td>
      <td>
        <select value={l.category_id} onChange={(e) => editLearned(l.id, Number(e.target.value))}>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </td>
      <td>
        <span className={`flag-pill flag-${l.flag}`} /> {l.flag === "green" ? "Confident" : "Tentative"}
      </td>
      <td>{l.occurrence_count}×</td>
      <td>{l.match_count}</td>
      <td className="actions">
        <button className="ghost danger" onClick={() => forgetLearned(l)}>
          Forget
        </button>
      </td>
    </tr>
  );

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
        onPickGeo={() => setScreen({ name: "geoform" })}
        onCancel={() => setScreen({ name: "list" })}
      />
    );
  }

  if (screen.name === "geoform") {
    return (
      <GeographyForm
        rule={screen.rule}
        categories={categories}
        costCenters={costCenters}
        onCancel={() => setScreen({ name: "list" })}
        onSaved={async () => {
          setScreen({ name: "list" });
          try {
            const r = await api.recategorize();
            await reloadRules();
            setNotice(
              `Location rule saved and applied — ${r.updated} of ${r.total} transaction(s) updated. Check the Workspace.`,
            );
          } catch (e) {
            await reloadRules();
            setError(e instanceof Error ? e.message : String(e));
          }
        }}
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

      <div className="segmented" role="tablist">
        <button
          role="tab"
          aria-selected={tab === "rules"}
          className={tab === "rules" ? "active" : ""}
          onClick={() => setTab("rules")}
        >
          Your rules{rules.length ? ` (${rules.length})` : ""}
        </button>
        <button
          role="tab"
          aria-selected={tab === "location"}
          className={tab === "location" ? "active" : ""}
          onClick={() => setTab("location")}
        >
          Location{geoRules.length ? ` (${geoRules.length})` : ""}
        </button>
        <button
          role="tab"
          aria-selected={tab === "learned"}
          className={tab === "learned" ? "active" : ""}
          onClick={() => setTab("learned")}
        >
          Learned{learned.length ? ` (${learned.length})` : ""}
        </button>
      </div>

      {tab === "rules" && (
      <>
      <div className="rules-section-head">
        <h3 className="rules-subhead">Your rules</h3>
        {rules.length > 0 && (
          <input
            className="rules-search"
            placeholder="Search rules…"
            value={rulesSearch}
            onChange={(e) => setRulesSearch(e.target.value)}
          />
        )}
      </div>
      {rules.length === 0 ? (
        <p className="muted">No rules yet. Click “+ New rule” to create one.</p>
      ) : rulesFiltered.length === 0 ? (
        <p className="muted">No rules match “{rulesSearch}”.</p>
      ) : (
        <table className="ctable">
          <thead>
            <tr>
              <th className="drag-col"></th>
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
            {rulesSearch.trim() ? (
              rulesFiltered.map((r) => ruleTr(r))
            ) : (
              <SortableList ids={rulesFiltered.map((r) => r.id)} onReorder={handleReorderRules}>
                {rulesFiltered.map((r) => (
                  <SortableRow key={r.id} id={r.id}>
                    {(drag) => ruleTr(r, drag)}
                  </SortableRow>
                ))}
              </SortableList>
            )}
          </tbody>
        </table>
      )}
      </>
      )}

      {tab === "location" && (
      <div className="learned-section">
        <div className="rules-section-head">
          <h3 className="rules-subhead">Location rules</h3>
          {geoRules.length > 0 && (
            <input
              className="rules-search"
              placeholder="Search location rules…"
              value={geoSearch}
              onChange={(e) => setGeoSearch(e.target.value)}
            />
          )}
        </div>
        <p className="panel-help">
          Attribute a charge by <strong>where it happened</strong> (parsed from the description).
          A location rule only sets the <strong>cost center</strong>, and its tag is always{" "}
          <strong>yellow</strong> (a location guess worth a glance). A rule that also names a
          category (e.g. “NYC + Travel → Joint”) wins over a plain location rule.
        </p>
        {geoRules.length === 0 ? (
          <p className="muted">
            No location rules yet. Click “+ New rule” → “Location-based rule”.
          </p>
        ) : geoFiltered.length === 0 ? (
          <p className="muted">No location rules match “{geoSearch}”.</p>
        ) : (
          <table className="ctable">
            <thead>
              <tr>
                <th className="drag-col"></th>
                <th>Name</th>
                <th>Location</th>
                <th>When category</th>
                <th>Cost center</th>
                <th>Priority</th>
                <th>Tagged</th>
                <th>Status</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {geoSearch.trim() ? (
                geoFiltered.map((g) => geoTr(g))
              ) : (
                <SortableList ids={geoFiltered.map((g) => g.id)} onReorder={handleReorderGeo}>
                  {geoFiltered.map((g) => (
                    <SortableRow key={g.id} id={g.id}>
                      {(drag) => geoTr(g, drag)}
                    </SortableRow>
                  ))}
                </SortableList>
              )}
            </tbody>
          </table>
        )}
      </div>
      )}

      {tab === "learned" && (
      <div className="learned-section">
        <div className="rules-section-head">
          <h3 className="rules-subhead">Learned from your confirmations</h3>
          {learned.length > 0 && (
            <input
              className="rules-search"
              placeholder="Search learned…"
              value={learnedSearch}
              onChange={(e) => setLearnedSearch(e.target.value)}
            />
          )}
        </div>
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
        ) : learnedFiltered.length === 0 ? (
          <p className="muted">No learned merchants match “{learnedSearch}”.</p>
        ) : (
          <table className="ctable">
            <thead>
              <tr>
                <th className="drag-col"></th>
                <th>Merchant</th>
                <th>Category</th>
                <th>Status</th>
                <th>Confirmed</th>
                <th>Tagged</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {learnedSearch.trim() ? (
                learnedFiltered.map((l) => learnedTr(l))
              ) : (
                <SortableList ids={learnedFiltered.map((l) => l.id)} onReorder={handleReorderLearned}>
                  {learnedFiltered.map((l) => (
                    <SortableRow key={l.id} id={l.id}>
                      {(drag) => learnedTr(l, drag)}
                    </SortableRow>
                  ))}
                </SortableList>
              )}
            </tbody>
          </table>
        )}
      </div>
      )}
    </div>
  );
}

// ─── Create-rule picker ─────────────────────────────────────────────────────────

function RulePicker({
  onPick,
  onPickGeo,
  onCancel,
}: {
  onPick: (kind: RuleKind) => void;
  onPickGeo: () => void;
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
        <button className="rule-card" onClick={onPickGeo}>
          <h3>Location-based rule</h3>
          <p>
            Attribute by where a charge happened (e.g. “anything in NYC → Curtis,” or “NYC tagged
            Travel → Joint”). Always sets the cost center, flagged yellow for review.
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
  const [preview, setPreview] = useState<RulePreview | null>(null);

  // At least one axis must be set; name + vendor pattern are always required.
  const valid = Boolean(name.trim() && vendorPattern.trim() && (categoryId || costCenterId));
  const selectedCc = costCenters.find((c) => c.id === Number(costCenterId));

  // Live "test against the last 50 transactions" (§5.2): debounced so typing
  // doesn't spam the backend. Shows how many recent rows the pattern would catch.
  useEffect(() => {
    if (!vendorPattern.trim()) {
      setPreview(null);
      return;
    }
    const handle = setTimeout(() => {
      api
        .previewRule({
          vendor_mode: vendorMode,
          vendor_pattern: vendorPattern.trim(),
          amount_min_cents: amountMin ? dollarsToCents(amountMin) : null,
          amount_max_cents: amountMax ? dollarsToCents(amountMax) : null,
          account_ids: accountIds,
        })
        .then(setPreview)
        .catch(() => setPreview(null));
    }, 400);
    return () => clearTimeout(handle);
  }, [vendorMode, vendorPattern, amountMin, amountMax, accountIds]);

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
              <span>
                Only on these accounts (optional — leave all unchecked for any card). The
                reimbursement account only uses rules that tick it.
              </span>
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
                    {a.kind === "central" && <em className="muted"> (reimbursement account)</em>}
                  </label>
                ))}
              </div>
            </div>
          )}
          {vendorPattern.trim() !== "" && (
            <div className="rule-preview">
              {preview == null ? (
                <span className="muted">Testing against recent transactions…</span>
              ) : preview.error ? (
                <span className="rule-preview-err">{preview.error}</span>
              ) : (
                <>
                  <span className={preview.matched > 0 ? "rule-preview-hit" : "muted"}>
                    Matches <strong>{preview.matched}</strong> of the last {preview.checked} transactions
                  </span>
                  {preview.samples.length > 0 && (
                    <ul className="rule-preview-samples">
                      {preview.samples.map((smp) => (
                        <li key={smp.id}>
                          <span className="muted">{smp.posted_date}</span> {smp.merchant ?? "—"}{" "}
                          <span className="muted">{formatCents(smp.amount_cents)}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              )}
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

// ─── Location-based (geography) form (§5.2.C) ────────────────────────────────────

function GeographyForm({
  rule,
  categories,
  costCenters,
  onCancel,
  onSaved,
}: {
  rule?: GeoRule;
  categories: Category[];
  costCenters: CostCenter[];
  onCancel: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(rule?.name ?? "");
  const [costCenterId, setCostCenterId] = useState(rule ? String(rule.cost_center_id) : "");
  const [city, setCity] = useState(rule?.match_city ?? "");
  const [variants, setVariants] = useState((rule?.match_city_variants ?? []).join("\n"));
  const [state, setState] = useState(rule?.match_state ?? "");
  const [categoryId, setCategoryId] = useState(rule?.match_category_id ? String(rule.match_category_id) : "");
  const [priority, setPriority] = useState(rule?.priority != null ? String(rule.priority) : "");
  const [notes, setNotes] = useState(rule?.notes ?? "");
  const [isActive, setIsActive] = useState(rule?.is_active ?? true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const variantList = variants
    .split("\n")
    .map((v) => v.trim())
    .filter(Boolean);
  // A location rule needs a cost center and at least one of city / variants / state.
  const valid = Boolean(costCenterId && (city.trim() || state.trim() || variantList.length > 0));
  // Sentinels can't be a rule target; only real cost centers.
  const realCostCenters = costCenters.filter((c) => !c.is_sentinel);
  const selectedCc = costCenters.find((c) => c.id === Number(costCenterId));

  async function save() {
    if (!valid) return;
    setSaving(true);
    setError(null);
    const body: GeoRuleInput = {
      name: name.trim() || null,
      cost_center_id: Number(costCenterId),
      match_city: city.trim() || null,
      match_city_variants: variantList,
      match_state: state.trim() || null,
      match_category_id: categoryId ? Number(categoryId) : null,
      priority: priority.trim() ? Number(priority) : null,
      notes: notes.trim() || null,
      is_active: isActive,
    };
    try {
      if (rule) await api.patchGeoRule(rule.id, body);
      else await api.createGeoRule(body);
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
        <h2>{rule ? "Edit" : "New"} location rule</h2>
        <button className="ghost" onClick={onCancel}>
          Cancel
        </button>
      </div>

      <div className="rule-form">
        <label className="rf-field">
          <span>Name (optional)</span>
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="e.g. NYC → Curtis"
          />
        </label>

        <label className="rf-field">
          <span>
            Cost center <span className="req">*</span>{" "}
            {selectedCc && (
              <em className="badge">{selectedCc.kind === "business" ? "Business" : "Personal"}</em>
            )}
          </span>
          <select value={costCenterId} onChange={(e) => setCostCenterId(e.target.value)}>
            <option value="">— pick one —</option>
            {realCostCenters.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>

        <fieldset className="rf-group">
          <legend>Match the location</legend>
          <p className="rf-hint">
            Set a city and/or a 2-letter state. Add accepted spellings (one per line) for the same
            place — e.g. a New York rule also accepting NYC, Brooklyn, Manhattan, Queens, Bronx.
          </p>
          <div className="rf-row">
            <label className="rf-field grow">
              <span>City</span>
              <input value={city} onChange={(e) => setCity(e.target.value)} placeholder="e.g. New York" />
            </label>
            <label className="rf-field">
              <span>State (code or name)</span>
              <input value={state} onChange={(e) => setState(e.target.value)} placeholder="e.g. NY" />
            </label>
          </div>
          <label className="rf-field">
            <span>Also accept these city spellings (one per line)</span>
            <textarea
              value={variants}
              onChange={(e) => setVariants(e.target.value)}
              rows={4}
              placeholder={"NYC\nBrooklyn\nManhattan\nQueens\nBronx"}
            />
          </label>
        </fieldset>

        <div className="rf-row">
          <label className="rf-field grow">
            <span>Only when category is (optional)</span>
            <select value={categoryId} onChange={(e) => setCategoryId(e.target.value)}>
              <option value="">— any category —</option>
              {categories
                .filter((c) => !c.is_sentinel)
                .map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
            </select>
          </label>
          <label className="rf-field">
            <span>Priority (optional)</span>
            <input
              value={priority}
              onChange={(e) => setPriority(e.target.value)}
              inputMode="numeric"
              placeholder="auto"
            />
          </label>
        </div>
        <p className="rf-hint">
          Higher priority wins when two location rules match. Leave blank to auto-set it (a rule
          with a category condition is more specific and wins by default).
        </p>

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
