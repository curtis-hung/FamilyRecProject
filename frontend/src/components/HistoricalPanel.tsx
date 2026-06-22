// Historical Excel import (slice 1B.1) — a dev/training tool, NOT part of the
// shipped operator experience (docs/architecture.md §8).
//
// Flow:
//   1. Drop a consolidated historical .xlsx. We read it as base64 and ask the
//      backend to preview every sheet (headers, sample rows, a suggested mapping).
//   2. For each sheet, choose a disposition (Import / Skip), a target account
//      (a specific card, or the auto "Historical (consolidated)" bucket), the
//      amount sign convention, and the column mapping — including the optional
//      historical "Category" column, which is overlaid on the cascade result.
//   3. Import. Rows land as source='excel_historical'; new historical category
//      labels become inactive proposals for you to review under Categories.
//
// Per §8.3 each sheet is mapped independently (year-to-year layouts vary).

import { useEffect, useMemo, useRef, useState } from "react";
import {
  api,
  fileToBase64,
  type Account,
  type HistoricalCategoryProposal,
  type HistoricalCategoryReview,
  type HistoricalImportResult,
  type HistoricalMergeDecision,
  type HistoricalPreview,
  type HistoricalRuleSeed,
  type HistoricalRuleSeedSelection,
  type HistoricalSeedExportResult,
  type HistoricalSheetPlan,
  type HistoricalSheetPreview,
} from "../api";

interface PlanState {
  action: "import" | "skip";
  account_id: number | null;
  flip_sign: boolean;
  transaction_date: string;
  posted_date: string;
  amount: string;
  description: string[];
  merchant: string;
  category: string;
  location: string;
  reference: string;
}

type Phase =
  | { kind: "idle" }
  | { kind: "previewing" }
  | { kind: "mapping"; preview: HistoricalPreview }
  | { kind: "importing" }
  | { kind: "result"; result: HistoricalImportResult };

function initialPlan(sheet: HistoricalSheetPreview): PlanState {
  const m = sheet.suggested_mapping;
  return {
    action: "import",
    account_id: null,
    flip_sign: false,
    transaction_date: m.transaction_date ?? "",
    posted_date: m.posted_date ?? "",
    amount: m.amount ?? "",
    description: m.description ?? [],
    merchant: m.merchant ?? "",
    category: m.category ?? "",
    location: m.location ?? "",
    reference: m.reference ?? "",
  };
}

function planValid(p: PlanState): boolean {
  return p.action === "skip" || Boolean(p.transaction_date && p.amount && p.description.length > 0);
}

function toPayload(sheetName: string, p: PlanState): HistoricalSheetPlan {
  return {
    sheet_name: sheetName,
    action: p.action,
    account_id: p.account_id,
    flip_sign: p.flip_sign,
    mapping:
      p.action === "import"
        ? {
            transaction_date: p.transaction_date,
            posted_date: p.posted_date || null,
            amount: p.amount,
            description: p.description,
            merchant: p.merchant || null,
            category: p.category || null,
            location: p.location || null,
            reference: p.reference || null,
          }
        : null,
  };
}

export function HistoricalPanel() {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [plans, setPlans] = useState<Record<string, PlanState>>({});
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [reviewKey, setReviewKey] = useState(0); // bumped after an import to refresh the review
  const fileRef = useRef<{ filename: string; b64: string } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    api.listAccounts({ only_active: true }).then(setAccounts).catch(() => setAccounts([]));
  }, []);

  function reset() {
    fileRef.current = null;
    setPlans({});
    setError(null);
    setPhase({ kind: "idle" });
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  async function handleFile(file: File) {
    setError(null);
    setPhase({ kind: "previewing" });
    try {
      const b64 = await fileToBase64(file);
      fileRef.current = { filename: file.name, b64 };
      const preview = await api.previewHistorical(file.name, b64);
      const next: Record<string, PlanState> = {};
      for (const sheet of preview.sheets) next[sheet.name] = initialPlan(sheet);
      setPlans(next);
      setPhase({ kind: "mapping", preview });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "idle" });
    }
  }

  function updatePlan(sheet: string, patch: Partial<PlanState>) {
    setPlans((prev) => ({ ...prev, [sheet]: { ...prev[sheet], ...patch } }));
  }

  async function doImport(preview: HistoricalPreview) {
    if (!fileRef.current) return;
    setError(null);
    setPhase({ kind: "importing" });
    try {
      const sheets = preview.sheets.map((s) => toPayload(s.name, plans[s.name]));
      const result = await api.importHistorical(fileRef.current.filename, fileRef.current.b64, sheets);
      setPhase({ kind: "result", result });
      setReviewKey((k) => k + 1); // new proposals may have appeared
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "mapping", preview });
    }
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) handleFile(file);
  }

  const importing = phase.kind === "importing";
  const anyImportInvalid =
    phase.kind === "mapping" &&
    phase.preview.sheets.some((s) => !planValid(plans[s.name]));
  const noneToImport =
    phase.kind === "mapping" &&
    phase.preview.sheets.every((s) => plans[s.name]?.action !== "import");

  return (
    <div className="panel import-panel">
      <h2>Historical Excel import</h2>
      <p className="panel-help">
        <strong>Dev / training tool.</strong> Bring years of historical transactions in from a
        consolidated workbook so trends and the learned vendor map have history to work with. Each
        sheet is mapped on its own (layouts vary year to year). Imported rows are marked historical:
        they show up in dashboards but stay out of the running tallies, and they're never shipped in
        the packaged app.
      </p>

      {error && <div className="panel-error">{error}</div>}

      {(phase.kind === "idle" || phase.kind === "previewing") && (
        <div
          className={dragging ? "dropzone dragging" : "dropzone"}
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          onClick={() => fileInputRef.current?.click()}
          role="button"
          tabIndex={0}
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) handleFile(f);
            }}
          />
          {phase.kind === "previewing" ? "Reading workbook…" : "Drop a historical .xlsx here, or click to browse"}
        </div>
      )}

      {phase.kind === "mapping" && (
        <>
          <p className="muted">
            {phase.preview.sheets.length} sheet{phase.preview.sheets.length === 1 ? "" : "s"} found in{" "}
            <strong>{fileRef.current?.filename}</strong>.
          </p>
          {phase.preview.sheets.map((sheet) => (
            <SheetCard
              key={sheet.name}
              sheet={sheet}
              plan={plans[sheet.name]}
              accounts={accounts}
              onChange={(patch) => updatePlan(sheet.name, patch)}
            />
          ))}
          <div className="mapping-actions">
            <button className="ghost" onClick={reset} disabled={importing}>
              Cancel
            </button>
            <button
              onClick={() => doImport(phase.preview)}
              disabled={importing || anyImportInvalid || noneToImport}
            >
              {importing ? "Importing…" : "Import"}
            </button>
          </div>
          {anyImportInvalid && (
            <p className="muted">Each sheet set to Import needs a date, amount, and description mapped.</p>
          )}
        </>
      )}

      {phase.kind === "importing" && <p className="muted">Importing… this can take a moment for large workbooks.</p>}

      {phase.kind === "result" && <ResultView result={phase.result} onDone={reset} />}

      <CategoryReview refreshKey={reviewKey} onApplied={() => setReviewKey((k) => k + 1)} />
      <RuleSeeds refreshKey={reviewKey} />
      <SeedExport />
    </div>
  );
}

// ─── Step 2 · Review historical categories ─────────────────────────────────────
//
// After importing, the historical "Category" labels exist as inactive proposals.
// This groups likely spelling variants, suggests merging each into an existing
// category (or promoting it), and applies the approved decisions in one batch.

type Decision = { action: "activate" | "merge" | "skip"; targetId: number | null };

function defaultDecision(p: HistoricalCategoryProposal): Decision {
  if (p.suggested_action === "merge" && p.suggested_target_id != null) {
    return { action: "merge", targetId: p.suggested_target_id };
  }
  return { action: "activate", targetId: null };
}

function CategoryReview({ refreshKey, onApplied }: { refreshKey: number; onApplied: () => void }) {
  const [review, setReview] = useState<HistoricalCategoryReview | null>(null);
  const [decisions, setDecisions] = useState<Record<number, Decision>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  function load() {
    api
      .getCategoryReview()
      .then((r) => {
        setReview(r);
        const d: Record<number, Decision> = {};
        for (const p of r.proposals) d[p.id] = defaultDecision(p);
        setDecisions(d);
      })
      .catch((e: Error) => setError(e.message));
  }

  useEffect(load, [refreshKey]);

  const proposals = review?.proposals ?? [];
  const counts = useMemo(() => {
    let activate = 0;
    let merge = 0;
    let skip = 0;
    for (const p of proposals) {
      const a = decisions[p.id]?.action;
      if (a === "activate") activate++;
      else if (a === "merge") merge++;
      else if (a === "skip") skip++;
    }
    return { activate, merge, skip };
  }, [proposals, decisions]);

  function setRow(id: number, value: string) {
    const dec: Decision = value.startsWith("merge:")
      ? { action: "merge", targetId: Number(value.slice("merge:".length)) }
      : { action: value as "activate" | "skip", targetId: null };
    setDecisions((prev) => ({ ...prev, [id]: dec }));
  }

  async function apply() {
    if (!review) return;
    setBusy(true);
    setError(null);
    setToast(null);
    try {
      const payload: HistoricalMergeDecision[] = review.proposals.map((p) => {
        const d = decisions[p.id] ?? defaultDecision(p);
        return { proposal_id: p.id, action: d.action, target_id: d.targetId };
      });
      const res = await api.applyCategoryReview(payload);
      setToast(
        `Activated ${res.activated}, merged ${res.merged} (${res.reassigned_transactions} transactions moved), skipped ${res.skipped}.`,
      );
      onApplied(); // bumps refreshKey → this list AND the Step 3 seeds reload
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  if (review === null) {
    return (
      <div className="hist-review">
        <h3>Step 2 · Review historical categories</h3>
        <p className="muted">{error ?? "Loading…"}</p>
      </div>
    );
  }

  return (
    <div className="hist-review">
      <h3>Step 2 · Review historical categories</h3>
      <p className="panel-help">
        Each label from your historical "Category" column is an inactive proposal until you decide
        what it is. <strong>Activate</strong> keeps it as a new canonical category; <strong>Merge</strong>{" "}
        folds its transactions into another category (handy for spelling variants like Groc → Groceries);{" "}
        <strong>Skip</strong> leaves it inactive for now. Suggestions are pre-selected.
      </p>

      {error && <div className="panel-error">{error}</div>}
      {toast && <div className="result-toast">{toast}</div>}

      {proposals.length === 0 ? (
        <p className="muted">No category proposals to review. Import a workbook with a Category column first.</p>
      ) : (
        <>
          <table className="ctable">
            <thead>
              <tr>
                <th>Historical label</th>
                <th className="num">Transactions</th>
                <th>Decision</th>
              </tr>
            </thead>
            <tbody>
              {proposals.map((p) => {
                const d = decisions[p.id] ?? defaultDecision(p);
                const value = d.action === "merge" && d.targetId != null ? `merge:${d.targetId}` : d.action;
                return (
                  <tr key={p.id}>
                    <td>
                      {p.name}
                      {p.suggested_action === "merge" && p.suggested_target_name && (
                        <span className="muted"> · looks like {p.suggested_target_name}</span>
                      )}
                    </td>
                    <td className="num">{p.txn_count}</td>
                    <td>
                      <select value={value} onChange={(e) => setRow(p.id, e.target.value)}>
                        <option value="activate">Activate as new category</option>
                        {review.targets
                          .filter((t) => t.id !== p.id)
                          .map((t) => (
                            <option key={t.id} value={`merge:${t.id}`}>
                              Merge into {t.name}
                              {t.is_active ? "" : " (proposed)"}
                            </option>
                          ))}
                        <option value="skip">Skip (leave inactive)</option>
                      </select>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>

          <div className="mapping-actions">
            <span className="muted">
              {counts.activate} activate · {counts.merge} merge · {counts.skip} skip
            </span>
            <button onClick={apply} disabled={busy}>
              {busy ? "Applying…" : "Apply decisions"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Per-sheet card ──────────────────────────────────────────────────────────

function SheetCard({
  sheet,
  plan,
  accounts,
  onChange,
}: {
  sheet: HistoricalSheetPreview;
  plan: PlanState;
  accounts: Account[];
  onChange: (patch: Partial<PlanState>) => void;
}) {
  const headers = sheet.headers;
  const importing = plan.action === "import";
  const valid = planValid(plan);

  function toggleDesc(col: string) {
    onChange({
      description: plan.description.includes(col)
        ? plan.description.filter((c) => c !== col)
        : [...plan.description, col],
    });
  }

  return (
    <div className={`hist-sheet${importing ? "" : " skipped"}`}>
      <div className="hist-sheet-head">
        <div>
          <strong>{sheet.name}</strong>
          <span className="muted"> · {sheet.row_count} rows</span>
          {importing && !valid && <span className="hist-warn"> · needs date, amount, description</span>}
        </div>
        <div className="hist-disposition">
          <label>
            <input
              type="radio"
              checked={plan.action === "import"}
              onChange={() => onChange({ action: "import" })}
            />
            Import
          </label>
          <label>
            <input
              type="radio"
              checked={plan.action === "skip"}
              onChange={() => onChange({ action: "skip" })}
            />
            Skip
          </label>
        </div>
      </div>

      {importing && (
        <div className="hist-sheet-body">
          <div className="hist-sheet-opts">
            <label className="mapping-field">
              <span>Attribute to</span>
              <select
                value={plan.account_id ?? ""}
                onChange={(e) => onChange({ account_id: e.target.value ? Number(e.target.value) : null })}
              >
                <option value="">Historical (consolidated)</option>
                {accounts.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.display_name}
                    {a.last4 ? ` ••${a.last4}` : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="hist-flip">
              <input
                type="checkbox"
                checked={plan.flip_sign}
                onChange={(e) => onChange({ flip_sign: e.target.checked })}
              />
              Flip amount sign (charges are positive in this sheet)
            </label>
          </div>

          <div className="mapping-grid">
            <ColPicker label="Date" required value={plan.transaction_date} headers={headers} onChange={(v) => onChange({ transaction_date: v })} />
            <ColPicker label="Posted date (optional)" value={plan.posted_date} headers={headers} onChange={(v) => onChange({ posted_date: v })} allowNone />
            <ColPicker label="Amount" required value={plan.amount} headers={headers} onChange={(v) => onChange({ amount: v })} />
            <ColPicker label="Category (optional)" value={plan.category} headers={headers} onChange={(v) => onChange({ category: v })} allowNone />
            <ColPicker label="Merchant (optional)" value={plan.merchant} headers={headers} onChange={(v) => onChange({ merchant: v })} allowNone />
            <ColPicker label="Location (optional)" value={plan.location} headers={headers} onChange={(v) => onChange({ location: v })} allowNone />
            <ColPicker label="Reference / ID (optional)" value={plan.reference} headers={headers} onChange={(v) => onChange({ reference: v })} allowNone />
            <div className="mapping-field">
              <span>
                Description <em className="req">*</em>
              </span>
              <div className="desc-cols">
                {headers.map((h) => (
                  <label key={h} className="desc-checkbox">
                    <input type="checkbox" checked={plan.description.includes(h)} onChange={() => toggleDesc(h)} />
                    {h}
                  </label>
                ))}
              </div>
            </div>
          </div>

          {sheet.sample_rows.length > 0 && (
            <details className="sample">
              <summary>
                Preview first {sheet.sample_rows.length} of {sheet.row_count} rows
              </summary>
              <div className="sample-scroll">
                <table className="ctable">
                  <thead>
                    <tr>
                      {headers.map((h) => (
                        <th key={h}>{h}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {sheet.sample_rows.map((r, i) => (
                      <tr key={i}>
                        {headers.map((h) => (
                          <td key={h}>{r[h]}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
          )}
        </div>
      )}
    </div>
  );
}

function ColPicker({
  label,
  value,
  headers,
  onChange,
  required,
  allowNone,
}: {
  label: string;
  value: string;
  headers: string[];
  onChange: (v: string) => void;
  required?: boolean;
  allowNone?: boolean;
}) {
  return (
    <label className="mapping-field">
      <span>
        {label} {required && <em className="req">*</em>}
      </span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {(allowNone || !required) && <option value="">—</option>}
        {required && !value && <option value="">Select a column…</option>}
        {headers.map((h) => (
          <option key={h} value={h}>
            {h}
          </option>
        ))}
      </select>
    </label>
  );
}

// ─── Result ──────────────────────────────────────────────────────────────────

function ResultView({ result, onDone }: { result: HistoricalImportResult; onDone: () => void }) {
  return (
    <div className="result">
      <div className="result-toast">
        <strong>
          Imported {result.imported} historical row{result.imported === 1 ? "" : "s"}
        </strong>
        ; {result.skipped} skipped as duplicate{result.skipped === 1 ? "" : "s"}
        {result.errors > 0 && <>; {result.errors} unreadable</>}.
      </div>

      <table className="ctable">
        <thead>
          <tr>
            <th>Sheet</th>
            <th>Disposition</th>
            <th>Attributed to</th>
            <th className="num">Imported</th>
            <th className="num">Skipped</th>
            <th className="num">Errors</th>
          </tr>
        </thead>
        <tbody>
          {result.sheets.map((s) => (
            <tr key={s.sheet_name}>
              <td>{s.sheet_name}</td>
              <td>{s.status}</td>
              <td>{s.account_display_name ?? "—"}</td>
              <td className="num">{s.imported}</td>
              <td className="num">{s.skipped}</td>
              <td className="num">{s.errors}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {result.sheets.some((s) => s.error_samples.length > 0) && (
        <details className="sample">
          <summary>Row errors</summary>
          <ul className="error-list">
            {result.sheets.flatMap((s) =>
              s.error_samples.map((e, i) => (
                <li key={`${s.sheet_name}-${i}`}>
                  <span className="muted">{s.sheet_name}:</span> {e}
                </li>
              )),
            )}
          </ul>
        </details>
      )}

      {result.created_categories.length > 0 && (
        <div className="hist-created">
          <p className="panel-help">
            {result.created_categories.length} new category label
            {result.created_categories.length === 1 ? "" : "s"} from your historical data were added
            as <strong>inactive proposals</strong>. Review and activate (or merge) them in{" "}
            <strong>Step 2</strong> below:
          </p>
          <div className="hist-chips">
            {result.created_categories.map((c) => (
              <span key={c} className="hist-chip">
                {c}
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="mapping-actions">
        <button onClick={onDone}>Import another</button>
      </div>
    </div>
  );
}

// ─── Step 3 · Seed rules from history ──────────────────────────────────────────
//
// Mines the imported history for strong merchant→category signals and proposes
// them as learned-vendor-map entries, so the operator's first live statements
// categorize from history instead of from scratch.

function RuleSeeds({ refreshKey }: { refreshKey: number }) {
  const [minCount, setMinCount] = useState(3);
  const [seeds, setSeeds] = useState<HistoricalRuleSeed[] | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  function load(min: number) {
    api
      .getRuleSeeds(min)
      .then((r) => {
        setSeeds(r.seeds);
        setSelected(new Set(r.seeds.map((x) => x.merchant))); // default: all checked
      })
      .catch((e: Error) => setError(e.message));
  }

  // Reload when history changes (import / category review apply) or min_count edits.
  useEffect(() => load(minCount), [refreshKey, minCount]);

  function toggle(merchant: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(merchant)) next.delete(merchant);
      else next.add(merchant);
      return next;
    });
  }

  async function apply() {
    if (!seeds) return;
    setBusy(true);
    setError(null);
    setToast(null);
    try {
      const selections: HistoricalRuleSeedSelection[] = seeds
        .filter((x) => selected.has(x.merchant))
        .map((x) => ({ merchant: x.merchant, category_id: x.category_id }));
      const res = await api.applyRuleSeeds(selections);
      setToast(`Created ${res.created} learned rule${res.created === 1 ? "" : "s"}; ${res.skipped} skipped.`);
      load(minCount);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  if (seeds === null) {
    return (
      <div className="hist-review">
        <h3>Step 3 · Seed rules from history</h3>
        <p className="muted">{error ?? "Loading…"}</p>
      </div>
    );
  }

  const selectedCount = seeds.filter((x) => selected.has(x.merchant)).length;

  return (
    <div className="hist-review">
      <h3>Step 3 · Seed rules from history</h3>
      <p className="panel-help">
        Merchants you categorized the same way often enough in history become <strong>learned rules</strong>{" "}
        (merchant → category), so live statements auto-categorize from day one. Only canonical (active)
        categories are proposed — run Step 2 first. Reaching 3 confirmations shows as "confident" (green).
      </p>

      <label className="hist-flip">
        Minimum occurrences
        <input
          type="number"
          min={1}
          value={minCount}
          onChange={(e) => setMinCount(Math.max(1, Number(e.target.value) || 1))}
          style={{ width: 64, marginLeft: 8 }}
        />
      </label>

      {error && <div className="panel-error">{error}</div>}
      {toast && <div className="result-toast">{toast}</div>}

      {seeds.length === 0 ? (
        <p className="muted">
          No merchant appears ≥ {minCount} times with a canonical category yet. Import more history, lower the
          threshold, or canonicalize categories in Step 2.
        </p>
      ) : (
        <>
          <table className="ctable">
            <thead>
              <tr>
                <th></th>
                <th>Merchant</th>
                <th>Category</th>
                <th className="num">Seen</th>
                <th>Confidence</th>
              </tr>
            </thead>
            <tbody>
              {seeds.map((x) => (
                <tr key={x.merchant}>
                  <td>
                    <input type="checkbox" checked={selected.has(x.merchant)} onChange={() => toggle(x.merchant)} />
                  </td>
                  <td>
                    {x.sample_merchant}
                    {x.distinct_categories > 1 && (
                      <span className="muted"> · also seen as {x.distinct_categories - 1} other</span>
                    )}
                  </td>
                  <td>{x.category_name}</td>
                  <td className="num">{x.count}</td>
                  <td className={x.confidence >= 0.9 ? "" : "muted"}>
                    {x.confidence >= 0.9 ? "confident" : "tentative"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>

          <div className="mapping-actions">
            <button
              className="ghost"
              onClick={() =>
                setSelected((prev) =>
                  prev.size === seeds.length ? new Set() : new Set(seeds.map((x) => x.merchant)),
                )
              }
            >
              {selected.size === seeds.length ? "Select none" : "Select all"}
            </button>
            <button onClick={apply} disabled={busy || selectedCount === 0}>
              {busy ? "Creating…" : `Create ${selectedCount} learned rule${selectedCount === 1 ? "" : "s"}`}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Step 4 · Export seed database (§8.4) ──────────────────────────────────────
//
// Seals the working DB into the shippable build/seed.db: strips all transaction
// history + import artifacts, keeps the categorization intelligence + setup +
// secrets, re-encrypted under the dev passphrase. Input artifact for the MSI
// build (slice 1B.2). Dev-only.

function SeedExport() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<HistoricalSeedExportResult | null>(null);

  async function run() {
    if (
      !window.confirm(
        "Export build/seed.db?\n\nThis writes a slimmed, shippable copy of your database " +
          "(no transactions — just categories, rules, the learned map, accounts, settings, and your API key). " +
          "An existing build/seed.db will be overwritten. Your working database is not touched.",
      )
    )
      return;
    setBusy(true);
    setError(null);
    try {
      setResult(await api.exportSeed());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="hist-review">
      <h3>Step 4 · Export seed database</h3>
      <p className="panel-help">
        Seal the trainer's setup into <code>build/seed.db</code> — the input the Windows installer bundles
        (slice 1B.2). It strips every transaction and import file but keeps categories, rules, the learned
        vendor map, accounts, settings, and the saved API key, re-encrypted under your current passphrase.
        Your working database is left untouched. Run this <strong>after</strong> Steps 1–3.
      </p>

      {error && <div className="panel-error">{error}</div>}

      <div className="mapping-actions">
        <button onClick={run} disabled={busy}>
          {busy ? "Exporting…" : "Export build/seed.db"}
        </button>
      </div>

      {result && (
        <div className="result">
          <div className="result-toast">
            Wrote <strong>{result.path}</strong>.
          </div>
          <div className="hist-export-grid">
            <div>
              <div className="dash-tally-label">Stripped</div>
              <ul className="hist-kv">
                {Object.entries(result.deleted).map(([k, v]) => (
                  <li key={k}>
                    {k.replace(/_/g, " ")} <span className="muted">{v}</span>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <div className="dash-tally-label">Kept (shipped)</div>
              <ul className="hist-kv">
                {Object.entries(result.kept).map(([k, v]) => (
                  <li key={k}>
                    {k.replace(/_/g, " ")} <span className="muted">{v}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
