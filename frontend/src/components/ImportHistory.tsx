// Import history — every past upload with how many of its rows currently live
// in the DB. Sits under the uploader on the Import tab. The verbatim
// skipped-rows panel stays part of the upload result (slice 1A.3); this is the
// "what have I imported?" log.

import { useEffect, useState } from "react";
import { api, type ImportHistoryItem } from "../api";

export function ImportHistory({ refreshKey }: { refreshKey: number }) {
  const [items, setItems] = useState<ImportHistoryItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .listImports()
      .then(setItems)
      .catch((e: Error) => setError(e.message));
  }, [refreshKey]);

  if (error) return <div className="panel-error">{error}</div>;
  if (items === null) return <p className="muted">Loading history…</p>;
  if (items.length === 0) return <p className="muted">No uploads yet.</p>;

  return (
    <table className="ctable history-table">
      <thead>
        <tr>
          <th>File</th>
          <th>Card</th>
          <th>Coverage</th>
          <th>Imported</th>
          <th>Uploaded</th>
        </tr>
      </thead>
      <tbody>
        {items.map((i) => (
          <tr key={i.id}>
            <td>{i.filename}</td>
            <td>{i.account_display_name ?? "—"}</td>
            <td className="muted">
              {i.coverage_start && i.coverage_end
                ? `${i.coverage_start} → ${i.coverage_end}`
                : "—"}
            </td>
            <td>{i.imported_count}</td>
            <td className="muted">{new Date(i.uploaded_at).toLocaleString()}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
