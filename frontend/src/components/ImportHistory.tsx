// Import history — every past upload with how many of its rows currently live
// in the DB. Sits under the uploader on the Import tab. The verbatim
// skipped-rows panel stays part of the upload result (slice 1A.3); this is the
// "what have I imported?" log.

import { useEffect, useState } from "react";
import { api, type ImportHistoryItem } from "../api";
import { askConfirm } from "./common/confirm";

// `onChanged` lets a parent refresh dependent views (e.g. the Reconcile tab's
// attribution queue) after an upload is deleted.
//
// `accountId` scopes the list to a single account's uploads. The Reconcile tab
// pins the uploader to the central reimbursement account, so passing its id
// makes this history show only files uploaded *there* — not the credit-card
// statements imported on the Import tab. When omitted, every upload is shown.
// excludeAccountId does the opposite: the Import tab's card mode hides the
// reimbursement account's statements (they have their own mode).
export function ImportHistory({
  refreshKey,
  onChanged,
  accountId,
  excludeAccountId,
}: {
  refreshKey: number;
  onChanged?: () => void;
  accountId?: number | null;
  excludeAccountId?: number | null;
}) {
  const [items, setItems] = useState<ImportHistoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  async function reload() {
    try {
      setItems(await api.listImports());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  useEffect(() => {
    reload();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshKey]);

  async function remove(item: ImportHistoryItem) {
    const ok = await askConfirm({
      title: `Delete the import "${item.filename}"?`,
      message:
        `Its ${item.imported_count} imported row${item.imported_count === 1 ? "" : "s"} (and any ` +
        `manual edits on them) are removed. You can re-import the file afterward; if another ` +
        `statement overlapped this one, re-import that one too to restore shared rows.`,
      confirmLabel: "Delete import",
      danger: true,
    });
    if (!ok) return;
    setBusyId(item.id);
    setError(null);
    try {
      await api.deleteImport(item.id);
      await reload();
      onChanged?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyId(null);
    }
  }

  if (error) return <div className="panel-error">{error}</div>;
  if (items === null) return <p className="muted">Loading history…</p>;

  // Scope to one account when asked (Reconcile tab → central account only).
  const rows = items.filter(
    (i) =>
      (accountId == null || i.account_id === accountId) &&
      (excludeAccountId == null || i.account_id !== excludeAccountId),
  );
  if (rows.length === 0) return <p className="muted">No uploads yet.</p>;

  return (
    <div className="list-scroll">
      <table className="ctable history-table">
        <thead>
          <tr>
            <th>File</th>
            {/* Redundant when every row is the same (pinned) account. */}
            {accountId == null && <th>Account</th>}
            <th>Coverage</th>
            <th>Imported</th>
            <th>Uploaded</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {rows.map((i) => (
            <tr key={i.id}>
              <td>{i.filename}</td>
              {accountId == null && <td>{i.account_display_name ?? "—"}</td>}
              <td className="muted nowrap">
                {i.coverage_start && i.coverage_end
                  ? `${i.coverage_start} → ${i.coverage_end}`
                  : "—"}
              </td>
              <td>{i.imported_count}</td>
              <td className="muted nowrap">{new Date(i.uploaded_at).toLocaleDateString()}</td>
              <td className="actions">
                <button className="ghost danger" disabled={busyId === i.id} onClick={() => remove(i)}>
                  {busyId === i.id ? "Deleting…" : "Delete"}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
