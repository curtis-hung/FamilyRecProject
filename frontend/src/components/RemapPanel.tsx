// "Fix mapping" — correct an account's column mapping after import
// (decision 2026-10-06). Opened from the Accounts tab, per account.
//
// Flow:
//   1. Edit — the same mapping form as Import, pre-filled with the mapping the
//      account uses now, live-previewed against the newest stored file.
//   2. Review — a dry run over every stored file of that layout: how many rows
//      change, sign flips, re-tags, newly readable lines, plus before/after
//      samples. Problems (a row the new mapping can't read) block Apply.
//   3. Apply — updates the same rows in place. Hand-set tags and edited notes
//      are kept; future imports use the corrected mapping.
//
// No browser confirm() popups: the review screen *is* the confirmation (and
// the in-app preview pane suppresses popups).

import { useEffect, useState } from "react";
import {
  api,
  formatCents,
  type Account,
  type ColumnMapping,
  type ImportPreview,
  type RemapInfo,
  type RemapLayout,
  type RemapResult,
} from "../api";
import { MappingForm } from "./ImportPanel";

type Phase =
  | { kind: "edit"; initial: ColumnMapping; attempt: number }
  | { kind: "checking"; mapping: ColumnMapping; attempt: number }
  | { kind: "review"; mapping: ColumnMapping; result: RemapResult; attempt: number }
  | { kind: "applying"; mapping: ColumnMapping; result: RemapResult; attempt: number }
  | { kind: "done"; result: RemapResult };

export function RemapPanel({
  account,
  onClose,
  onApplied,
}: {
  account: Account;
  onClose: () => void;
  onApplied?: () => void;
}) {
  const [info, setInfo] = useState<RemapInfo | null>(null);
  const [layoutSig, setLayoutSig] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getRemap(account.id)
      .then((i) => {
        setInfo(i);
        const first = i.layouts[0];
        if (first) {
          setLayoutSig(first.signature);
          setPhase({ kind: "edit", initial: first.mapping, attempt: 0 });
        }
      })
      .catch((e: Error) => setError(e.message));
  }, [account.id]);

  const layout = info?.layouts.find((l) => l.signature === layoutSig) ?? null;

  function pickLayout(sig: string) {
    const l = info?.layouts.find((x) => x.signature === sig);
    if (!l) return;
    setLayoutSig(sig);
    setError(null);
    setPhase({ kind: "edit", initial: l.mapping, attempt: 0 });
  }

  async function review(mapping: ColumnMapping, attempt: number) {
    if (!layout) return;
    setError(null);
    setPhase({ kind: "checking", mapping, attempt });
    try {
      const result = await api.previewRemap(account.id, layout.signature, mapping);
      setPhase({ kind: "review", mapping, result, attempt });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "edit", initial: mapping, attempt: attempt + 1 });
    }
  }

  async function apply(mapping: ColumnMapping, preview: RemapResult, attempt: number) {
    if (!layout) return;
    setError(null);
    setPhase({ kind: "applying", mapping, result: preview, attempt });
    try {
      const result = await api.applyRemap(account.id, layout.signature, mapping);
      setPhase({ kind: "done", result });
      onApplied?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "review", mapping, result: preview, attempt });
    }
  }

  return (
    <div className="remap-panel">
      <div className="remap-head">
        <h3>Fix mapping — {account.display_name}</h3>
        <button className="ghost" onClick={onClose}>
          Close
        </button>
      </div>
      <p className="panel-help">
        Picked the wrong column or amount style when importing? Correct it here. The app re-reads
        this account's stored statements with the new mapping and updates the{" "}
        <strong>same rows</strong>: categories and cost centers you set by hand, and notes you
        edited, are kept. Future imports of this layout use the corrected mapping too.
      </p>

      {error && <div className="panel-error">{error}</div>}
      {info === null && !error && <p className="muted">Loading…</p>}

      {info && info.legacy_files.length > 0 && (
        <div className="remap-legacy">
          {info.legacy_files.length} older import{info.legacy_files.length === 1 ? " was" : "s were"}{" "}
          made before the app kept a copy of each file, so{" "}
          {info.legacy_files.length === 1 ? "it" : "they"} can't be re-mapped:{" "}
          <em>{info.legacy_files.map((f) => f.filename).join(", ")}</em>. To make{" "}
          {info.legacy_files.length === 1 ? "it" : "them"} fixable, delete and import{" "}
          {info.legacy_files.length === 1 ? "it" : "each"} again once (under Coverage &amp;
          imports, in a regular browser).
        </div>
      )}

      {info && info.layouts.length === 0 && (
        <p className="muted">No statements with a stored copy for this account yet.</p>
      )}

      {info && info.layouts.length > 1 && (
        <label className="remap-layout-pick">
          <span>Statement layout</span>
          <select value={layoutSig ?? ""} onChange={(e) => pickLayout(e.target.value)}>
            {info.layouts.map((l, i) => (
              <option key={l.signature} value={l.signature}>
                Layout {i + 1}: {l.headers.slice(0, 4).join(", ")}
                {l.headers.length > 4 ? ", …" : ""} ({l.files.length} file
                {l.files.length === 1 ? "" : "s"})
              </option>
            ))}
          </select>
        </label>
      )}

      {info && layout && phase && (
        <>
          <p className="muted">
            Applies to {layout.files.length} statement{layout.files.length === 1 ? "" : "s"}:{" "}
            {layout.files.map((f) => f.filename).join(", ")}
          </p>

          {(phase.kind === "edit" || phase.kind === "checking") && (
            <MappingForm
              key={`${layout.signature}:${phase.attempt}`}
              preview={asPreview(info, layout)}
              initial={phase.kind === "edit" ? phase.initial : phase.mapping}
              accountId={account.id}
              content={layout.sample_content}
              contentB64={null}
              onCancel={onClose}
              onSubmit={(m) => review(m, phase.attempt)}
              submitLabel={phase.kind === "checking" ? "Checking…" : "Review changes"}
              showSave={false}
            />
          )}

          {(phase.kind === "review" || phase.kind === "applying") && (
            <ReviewView
              result={phase.result}
              busy={phase.kind === "applying"}
              onBack={() =>
                setPhase({ kind: "edit", initial: phase.mapping, attempt: phase.attempt + 1 })
              }
              onApply={() => apply(phase.mapping, phase.result, phase.attempt)}
            />
          )}

          {phase.kind === "done" && (
            <div className="result">
              <div className="result-toast">
                <strong>Mapping fixed.</strong> {phase.result.updated} row
                {phase.result.updated === 1 ? "" : "s"} updated
                {phase.result.added > 0 && <>, {phase.result.added} added</>}
                {phase.result.retagged > 0 && <>, {phase.result.retagged} re-tagged</>}.
              </div>
              {phase.result.sign_warning && (
                <div className="sign-warning">⚠️ {phase.result.sign_warning}</div>
              )}
              <div className="mapping-actions">
                <button onClick={onClose}>Done</button>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

// MappingForm takes an import preview; build one from the stored layout.
function asPreview(info: RemapInfo, layout: RemapLayout): ImportPreview {
  return {
    headers: layout.headers,
    signature: layout.signature,
    bank_display: info.bank_display,
    saved_mapping: layout.mapping,
    suggested_mapping: layout.suggested_mapping,
    sample_rows: [],
    row_count: 0,
  };
}

function ReviewView({
  result,
  busy,
  onBack,
  onApply,
}: {
  result: RemapResult;
  busy: boolean;
  onBack: () => void;
  onApply: () => void;
}) {
  const blocked = result.problems.length > 0;
  const nothing = result.updated === 0 && result.added === 0;
  return (
    <div className="remap-review">
      <h4>Review changes</h4>
      {blocked ? (
        <div className="panel-error">
          <strong>This mapping can't be applied — nothing has changed.</strong>{" "}
          {result.unreadable > 0
            ? `${result.unreadable} of your ${result.rows_matched} existing rows couldn't be read with it. `
            : ""}
          Go back to the mapping, fix the cause below, and review again:
          <ul>
            {result.problems.slice(0, 20).map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
          {result.problems.length > 20 && <p>…and {result.problems.length - 20} more.</p>}
        </div>
      ) : (
        <ul className="remap-summary">
          <li>
            <strong>{result.updated}</strong> of {result.rows_matched} existing row
            {result.rows_matched === 1 ? "" : "s"} will change
            {result.sign_flips > 0 && (
              <>
                {" "}
                — <strong>{result.sign_flips}</strong> switch money in ↔ money out
              </>
            )}
            .
          </li>
          {result.retagged > 0 && (
            <li>
              {result.retagged} will be re-tagged, because their description or amount changed.
            </li>
          )}
          {result.kept_manual > 0 && (
            <li>{result.kept_manual} have tags you set by hand — those tags are kept.</li>
          )}
          {result.added > 0 && (
            <li>{result.added} line(s) the old mapping couldn't read will be imported as new rows.</li>
          )}
          {result.skipped_duplicates > 0 && (
            <li>{result.skipped_duplicates} newly readable line(s) already exist and will be skipped.</li>
          )}
          {result.left_as_is > 0 && (
            <li>{result.left_as_is} row(s) are left as they are (split deposits).</li>
          )}
        </ul>
      )}

      {!blocked && result.sign_warning && (
        <div className="sign-warning">⚠️ {result.sign_warning}</div>
      )}

      {result.samples.length > 0 && (
        <div className="sample-scroll">
          <table className="ctable">
            <thead>
              <tr>
                <th>Line</th>
                <th>Before</th>
                <th className="amt">Amount</th>
                <th>After</th>
                <th className="amt">Amount</th>
              </tr>
            </thead>
            <tbody>
              {result.samples.map((r, i) => (
                <tr key={i}>
                  <td className="muted">{r.line}</td>
                  <td>
                    <span className="muted">{r.before_date}</span> {r.before_description}
                  </td>
                  <td className={`amt ${r.before_amount_cents < 0 ? "neg" : "pos"}`}>
                    {formatCents(r.before_amount_cents)}
                  </td>
                  <td>
                    <span className="muted">{r.after_date}</span> {r.after_description}
                  </td>
                  <td className={`amt ${r.after_amount_cents < 0 ? "neg" : "pos"}`}>
                    {formatCents(r.after_amount_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {result.updated > result.samples.length && (
            <p className="muted">
              Showing the first {result.samples.length} of {result.updated} changed rows.
            </p>
          )}
        </div>
      )}

      <div className="mapping-actions">
        <button className="ghost" onClick={onBack} disabled={busy}>
          Back to mapping
        </button>
        <button onClick={onApply} disabled={busy || blocked || nothing}>
          {busy
            ? "Applying…"
            : blocked
              ? "Can't apply"
              : nothing
              ? "Nothing to change"
              : `Apply to ${result.updated + result.added} row${result.updated + result.added === 1 ? "" : "s"}`}
        </button>
      </div>
    </div>
  );
}
