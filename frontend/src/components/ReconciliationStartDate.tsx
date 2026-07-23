// Reconciliation start date editor.
//
// The dashboard building tally is the signed sum of a building's charges *since
// this date* (house-rules §8.2). It's set once in the setup wizard; this control
// lets it be changed afterward. Rendered in both Dashboards (where the effect
// shows) and Set up → People & Buildings.
//
// Changing it re-scopes every building's tally, so on save the parent should
// refresh whatever shows tallies (pass `onSaved`).

import { useEffect, useState } from "react";
import { api } from "../api";

export function ReconciliationStartDate({ onSaved }: { onSaved?: () => void }) {
  const [current, setCurrent] = useState<string | null | undefined>(undefined); // undefined = loading
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .setupStatus()
      .then((s) => {
        setCurrent(s.reconciliation_start_date);
        setValue(s.reconciliation_start_date ?? "");
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  const dirty = value !== (current ?? "");

  async function save() {
    if (!value || !dirty) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const s = await api.setReconciliationStartDate(value);
      setCurrent(s.reconciliation_start_date);
      setValue(s.reconciliation_start_date ?? value);
      setSaved(true);
      onSaved?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="recon-start">
      <div className="recon-start-row">
        <label className="recon-start-field">
          <span>Reconciliation start date</span>
          <input
            type="date"
            value={value}
            disabled={current === undefined || busy}
            onChange={(e) => {
              setValue(e.target.value);
              setSaved(false);
            }}
          />
        </label>
        <button onClick={save} disabled={busy || !value || !dirty}>
          {busy ? "Saving…" : "Save"}
        </button>
        {saved && !dirty && <span className="recon-start-ok">Saved ✓</span>}
      </div>
      {error && <div className="panel-error">{error}</div>}
      <p className="recon-start-help muted">
        Building tallies count charges dated on or after this date — move it earlier to include
        older charges. (Reconciliation <em>runs</em> use their own window and aren't affected.)
      </p>
    </div>
  );
}
