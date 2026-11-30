// Live, normalized import preview — a shared table plus a debounced fetch hook,
// used by both the CSV import (ImportPanel) and the historical Excel import
// (HistoricalPanel). It shows what an import *would* produce for the first rows
// under the current mapping (signed amount, parsed dates, merchant, location,
// notes), so the operator sees the effect of their column choices — and the
// historical flip-sign toggle — before committing. Backed by the backend
// dry-run endpoints, so the preview always matches the real import.

import { useEffect, useRef, useState } from "react";
import { formatCents, type NormalizedPreview } from "../../api";

// Debounced, race-safe preview fetch. `makeRequest` returns a Promise, or null
// when the mapping isn't complete enough to preview (we then clear it). Re-fires
// whenever any value in `deps` changes; only the latest response is applied, so
// fast typing can't leave a stale preview on screen.
export function useDebouncedPreview(
  makeRequest: () => Promise<NormalizedPreview> | null,
  deps: unknown[],
  delayMs = 350,
): { preview: NormalizedPreview | null; loading: boolean } {
  const [preview, setPreview] = useState<NormalizedPreview | null>(null);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);
  useEffect(() => {
    const mine = ++seq.current;
    const timer = setTimeout(async () => {
      const req = makeRequest();
      if (!req) {
        if (mine === seq.current) {
          setPreview(null);
          setLoading(false);
        }
        return;
      }
      setLoading(true);
      try {
        const r = await req;
        if (mine === seq.current) setPreview(r);
      } catch {
        // Ignore transient errors mid-typing; the next change retries.
      } finally {
        if (mine === seq.current) setLoading(false);
      }
    }, delayMs);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return { preview, loading };
}

export function LivePreview({
  preview,
  loading,
  incompleteHint,
  onUseTemplate,
}: {
  preview: NormalizedPreview | null;
  loading: boolean;
  incompleteHint?: string;
  /** Apply the recognised issuer layout (shown on a "looks like <issuer>" warning). */
  onUseTemplate?: () => void;
}) {
  if (!preview) {
    return (
      <p className="muted live-preview-hint">
        {incompleteHint ?? "Choose date, amount, and description to see a preview."}
      </p>
    );
  }
  if (preview.mapping_error) {
    return (
      <p className="muted live-preview-hint">Finish mapping to preview: {preview.mapping_error}</p>
    );
  }
  return (
    <div className="live-preview">
      {preview.sign_warning && <div className="sign-warning">⚠️ {preview.sign_warning}</div>}
      {/* "Does this download look mapped wrong?" — each with its fix where there's one. */}
      {(preview.warnings ?? []).map((w) => (
        <div key={w.code} className="sign-warning">
          ⚠️ {w.message}
          {w.code === "template_mismatch" && onUseTemplate && preview.template_mapping && (
            <button className="ghost" onClick={onUseTemplate}>
              Use the {preview.template_display} layout
            </button>
          )}
        </div>
      ))}
      <div className="live-preview-head">
        <strong>Preview</strong> — first {preview.rows.length} row
        {preview.rows.length === 1 ? "" : "s"} as they'll import
        {loading && <span className="muted"> · updating…</span>}
      </div>
      <div className="sample-scroll">
        <table className="ctable">
          <thead>
            <tr>
              <th>Date</th>
              <th className="amt">Amount</th>
              <th>Merchant</th>
              <th>Category</th>
              <th>Cost center</th>
              <th>Description</th>
              <th>Location</th>
              <th>Notes</th>
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((r, i) => (
              <tr key={i}>
                <td>{r.posted_date}</td>
                <td className={`amt ${r.amount_cents < 0 ? "neg" : "pos"}`}>
                  {formatCents(r.amount_cents)}
                </td>
                <td>{r.merchant ?? "—"}</td>
                <td>{r.category_name}</td>
                <td>{r.cost_center_name}</td>
                <td className="live-desc">{r.description_raw}</td>
                <td>{[r.location_city, r.location_state].filter(Boolean).join(", ") || "—"}</td>
                <td>{r.notes ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {preview.row_errors.length > 0 && (
        <ul className="error-list live-preview-errors">
          {preview.row_errors.map((e, i) => (
            <li key={i}>
              Row {e.line}: {e.reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
