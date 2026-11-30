// Per-transaction "Why?" side panel (slice 1A.7, §6).
//
// Slides in from the right when you click a row's ⓘ. Shows, per axis, what
// produced the current tag (rule / learned map / manual / sentinel) with its
// confidence; an override control (reuses the manual-override path, which also
// teaches the learned vendor map); and the change history.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  api,
  formatCents,
  type Category,
  type CostCenter,
  type FlagColor,
  type Transaction,
  type TransactionDetail,
} from "../api";
import { RulePatternReach, suggestPattern } from "./CentralTagEditor";

const SOURCE_LABEL: Record<string, string> = {
  recurring_expectation: "Recurring bill",
  one_off_rule: "One-off rule",
  learned_vendor_map: "Learned from your edits",
  geography_rule: "Location rule",
  card_default: "Card default",
  claude_api: "AI suggestion",
  manual_user: "You set this",
  sentinel: "Unresolved",
  historical_seed: "Historical import",
  // Reimbursement account (Reconcile tab).
  central_deposit: "Reimbursement deposit",
  deposit_map: "Learned payer (Reconcile)",
  deposit_split: "Split deposit (Reconcile)",
};

// The "Make a rule" pattern. Reimbursement-account rows use the same short
// pattern as the Reconcile tab ("CITI AUTOPAY", not the whole line with its
// changing ID numbers), so the rule actually catches next month's rows.
function rulePatternFor(d: TransactionDetail): string {
  const text = d.merchant ?? d.description_raw;
  return (d.reimbursement_account ? suggestPattern(d.description_raw) : text).toLowerCase().trim();
}

function Pill({ flag }: { flag: FlagColor }) {
  return <span className={`flag-pill flag-${flag}`} title={flag} />;
}

function pct(c: number | null): string {
  return c == null ? "—" : `${Math.round(c * 100)}%`;
}

function Axis({
  title,
  flag,
  source,
  refName,
  confidence,
  explanation,
}: {
  title: string;
  flag: FlagColor;
  source: string;
  refName: string | null;
  confidence: number | null;
  explanation: string | null;
}) {
  return (
    <div className="why-axis">
      <div className="why-axis-head">
        <Pill flag={flag} /> {title}
      </div>
      <div className="why-source">{SOURCE_LABEL[source] ?? source}</div>
      {refName && <div className="why-ref">“{refName}”</div>}
      {explanation && <p className="why-expl">{explanation}</p>}
      <div className="why-conf muted">confidence: {pct(confidence)}</div>
    </div>
  );
}

export function TransactionPanel({
  txnId,
  categories,
  costCenters,
  onClose,
  onSaved,
}: {
  txnId: number;
  categories: Category[];
  costCenters: CostCenter[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const [d, setD] = useState<TransactionDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [catId, setCatId] = useState("");
  const [ccId, setCcId] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [asking, setAsking] = useState(false);
  const [ruleMsg, setRuleMsg] = useState<string | null>(null);
  // Reimbursement-account rows review the rule first (editable pattern + what it
  // would catch), as on the Reconcile tab: a short bank prefix like "ach deposit"
  // could otherwise re-tag deposits that belong to other buildings.
  const [reviewPattern, setReviewPattern] = useState<string | null>(null);
  const [accountRows, setAccountRows] = useState<Transaction[] | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);

  const load = useCallback(async () => {
    const detail = await api.getTransaction(txnId);
    setD(detail);
    setCatId(String(detail.category_id));
    setCcId(String(detail.cost_center_id));
  }, [txnId]);

  useEffect(() => {
    setD(null);
    setReviewPattern(null);
    setAccountRows(null);
    load().catch((e: Error) => setError(e.message));
  }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Move focus into the dialog on open so keyboard/screen-reader users land here.
  useEffect(() => {
    closeRef.current?.focus();
  }, []);

  async function saveOverride() {
    if (!d) return;
    const patch: { category_id?: number; cost_center_id?: number } = {};
    if (Number(catId) !== d.category_id) patch.category_id = Number(catId);
    if (Number(ccId) !== d.cost_center_id) patch.cost_center_id = Number(ccId);
    if (!patch.category_id && !patch.cost_center_id) return;
    setSaving(true);
    setError(null);
    try {
      await api.overrideTransaction(d.id, patch);
      await load();
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  async function confirmAsCorrect() {
    if (!d) return;
    setConfirming(true);
    setError(null);
    try {
      await api.confirmTransaction(d.id);
      await load();
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setConfirming(false);
    }
  }

  async function askAi() {
    if (!d) return;
    setAsking(true);
    setError(null);
    try {
      const detail = await api.classifyTransaction(d.id);
      setD(detail);
      setCatId(String(detail.category_id));
      setCcId(String(detail.cost_center_id));
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setAsking(false);
    }
  }

  function ruleTargets(row: TransactionDetail): { catId: number | null; ccId: number | null } {
    const cat = categories.find((c) => c.id === row.category_id);
    const cc = costCenters.find((c) => c.id === row.cost_center_id);
    return {
      catId: cat && !cat.is_sentinel ? row.category_id : null,
      ccId: cc && !cc.is_sentinel ? row.cost_center_id : null,
    };
  }

  // "Save as a rule": card rows save at once; reimbursement-account rows open the
  // review step first.
  function startRule() {
    if (!d) return;
    const { catId, ccId } = ruleTargets(d);
    if (!catId && !ccId) {
      setError("Set a real category or cost center on this row first, then save the rule.");
      return;
    }
    setError(null);
    setRuleMsg(null);
    if (!d.reimbursement_account) {
      saveAsRule(rulePatternFor(d));
      return;
    }
    setReviewPattern(rulePatternFor(d));
    if (accountRows === null) {
      api
        .listTransactions({ flag: "all", account_id: d.account_id, limit: 5000 })
        .then((r) => setAccountRows(r.rows))
        .catch((e: Error) => setError(e.message));
    }
  }

  async function saveAsRule(rawPattern: string) {
    if (!d) return;
    const { catId, ccId } = ruleTargets(d);
    const pattern = rawPattern.trim().toLowerCase();
    if (!pattern) return;
    try {
      const rule = await api.createRule({
        kind: "one_off_rule",
        name: `Rule: ${pattern}`.slice(0, 120),
        vendor_mode: "substring",
        vendor_pattern: pattern,
        category_id: catId,
        cost_center_id: ccId,
        account_ids: [d.account_id],
      });
      // Only the rows this rule matches change (not a global re-run).
      const res = await api.applyRule(rule.id);
      setReviewPattern(null);
      setRuleMsg(
        `Saved a rule — any “${pattern}” row tags this way` +
          (res.updated > 0 ? ` (${res.updated} other row${res.updated === 1 ? "" : "s"} updated)` : "") +
          ". Edit it in the Rules tab.",
      );
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const dirty = d ? Number(catId) !== d.category_id || Number(ccId) !== d.cost_center_id : false;

  return (
    <aside className="why-panel" role="dialog" aria-modal="true" aria-label="Transaction details">
      <div className="why-head">
        <strong>Why?</strong>
        <button className="ghost" ref={closeRef} onClick={onClose} title="Close (Esc)" aria-label="Close">
          ✕
        </button>
      </div>

      {error && <div className="panel-error">{error}</div>}
      {d === null ? (
        <p className="muted">Loading…</p>
      ) : (
        <>
          <div className="why-summary">
            <div className="why-merchant">{d.merchant ?? d.description_raw}</div>
            <div className="muted">
              {d.posted_date} · {d.account_display_name}
              {d.account_last4 ? ` ••${d.account_last4}` : ""}
            </div>
            <div className={`why-amount ${d.amount_cents < 0 ? "neg" : "pos"}`}>
              {formatCents(d.amount_cents)}
            </div>
            <div className="muted why-desc">{d.description_raw}</div>
            {(d.location_city || d.location_state) && (
              <div className="muted why-desc">
                📍 {[d.location_city, d.location_state].filter(Boolean).join(", ")}
              </div>
            )}
          </div>

          {/* Reimbursement-account rows: how tagging here maps to the Reconcile tab. */}
          {d.split_portion ? (
            <div className="why-central">
              🏦 One building's part of a <strong>split deposit</strong>. Change or undo the split on the{" "}
              <strong>Reconcile</strong> tab (Split deposits) — undoing it replaces this row with the
              original deposit.
            </div>
          ) : (
            d.reimbursement_account && (
              <div className="why-central">
                🏦 <strong>Reimbursement account.</strong>{" "}
                {d.amount_cents > 0
                  ? "A reimbursement: set its cost center to the building it reimburses — same as Assign on the Reconcile tab, and it teaches the payer for next time. Not a reimbursement (a transfer, interest)? Use a category left out of totals, e.g. Transfer + Joint."
                  : "Money out: a card payment or transfer takes a category left out of totals (e.g. Transfer + Joint) so it isn't counted twice; a real expense takes its person or building."}{" "}
                It leaves the Reconcile tab's review list as soon as it's tagged.
              </div>
            )
          )}

          <div className="why-axes">
            <Axis
              title="Category"
              flag={d.category_flag}
              source={d.categorizer_source}
              refName={d.categorizer_ref_name}
              confidence={d.categorizer_confidence}
              explanation={d.categorizer_explanation}
            />
            <Axis
              title="Cost center"
              flag={d.entity_flag}
              source={d.entity_source}
              refName={d.entity_ref_name}
              confidence={d.entity_confidence}
              explanation={d.entity_explanation}
            />
          </div>

          {d.flag_color_effective !== "green" && (
            <div className="why-confirm-row">
              <button className="why-confirm" onClick={confirmAsCorrect} disabled={confirming}>
                {confirming ? "Confirming…" : "✓ Confirm as correct"}
              </button>
              <p className="muted why-hint">
                Accepts the current category and cost center (including any inferred ones) as-is
                and marks this row resolved (green). Anything still unset stays for you to fill in.
              </p>
            </div>
          )}

          <div className="why-override">
            <h4>Or change it</h4>
            <label className="rf-field">
              <span>Category</span>
              <select value={catId} onChange={(e) => setCatId(e.target.value)}>
                {categories.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
            <label className="rf-field">
              <span>Cost center</span>
              <select value={ccId} onChange={(e) => setCcId(e.target.value)}>
                {costCenters.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
            <button onClick={saveOverride} disabled={!dirty || saving}>
              {saving ? "Saving…" : "Save"}
            </button>
            <p className="muted why-hint">
              Setting a real category teaches the system this merchant, so future ones tag
              themselves.
            </p>
          </div>

          <div className="why-ai">
            <h4>Ask AI</h4>
            <button className="ghost" onClick={askAi} disabled={asking}>
              {asking ? "Asking…" : "🤖 Ask AI to categorize"}
            </button>
            <p className="muted why-hint">
              Sends a scrubbed summary (no names or card numbers) to Claude for a category and a
              personal/business guess. Always yellow until you confirm. Needs an API key in
              Settings.
              {d.reimbursement_account &&
                " On the reimbursement account it only fills a blank — a building match, a rule or a split is never re-guessed."}
            </p>
            {(() => {
              const ai = d.events.find((e) => e.kind === "claude_api");
              if (!ai || !ai.payload) return null;
              return (
                <details className="why-ai-payload">
                  <summary>What was sent / what came back</summary>
                  <div className="muted">Sent:</div>
                  <pre>{JSON.stringify(ai.payload.request, null, 2)}</pre>
                  <div className="muted">Response:</div>
                  <pre>{JSON.stringify(ai.payload.response, null, 2)}</pre>
                </details>
              );
            })()}
          </div>

          <div className="why-makerule">
            <h4>Make a rule</h4>
            {reviewPattern === null ? (
              <>
                <button className="ghost" onClick={startRule}>
                  Save as a rule
                </button>
                <p className="muted why-hint">
                  {d.reimbursement_account
                    ? "Turns this row's category/cost-center into a rule on the reimbursement account only. You'll check the pattern and what it matches before saving."
                    : `Turns this row's category/cost-center into a one-off rule (vendor contains “${rulePatternFor(d)}”) and applies it to matching rows now. Edit or broaden it in the Rules tab.`}
                </p>
              </>
            ) : (
              <div className="why-rule-review">
                <p className="muted why-hint">Tag every reimbursement-account row containing:</p>
                <RulePatternReach
                  accountRows={accountRows}
                  pattern={reviewPattern}
                  onPattern={setReviewPattern}
                  excludeId={d.id}
                  targetCostCenterId={ruleTargets(d).ccId}
                  targetCategoryId={ruleTargets(d).catId}
                  categories={categories}
                />
                <div className="mapping-actions">
                  <button className="ghost" onClick={() => setReviewPattern(null)}>
                    Cancel
                  </button>
                  <button onClick={() => saveAsRule(reviewPattern)} disabled={!reviewPattern.trim()}>
                    Save rule
                  </button>
                </div>
              </div>
            )}
            {ruleMsg && (
              <div className="rules-notice" onClick={() => setRuleMsg(null)}>
                {ruleMsg}
              </div>
            )}
          </div>

          <div className="why-history">
            <h4>History</h4>
            {d.events.length === 0 ? (
              <p className="muted">No changes recorded yet.</p>
            ) : (
              <ul>
                {d.events.map((e, i) => (
                  <li key={i}>
                    <span className="muted">{new Date(e.created_at).toLocaleString()}</span> —{" "}
                    {e.kind.replace(/_/g, " ")}
                    {/* A tie between two equally specific rules: name both. */}
                    {e.kind === "rule_conflict" && e.payload?.tied_name
                      ? ` (${e.payload.axis}): '${String(e.payload.name)}' ties with '${String(e.payload.tied_name)}'`
                      : ""}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </aside>
  );
}
