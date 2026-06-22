// Reconciliation (Phase 2) — the central reimbursement account.
//
// Chunk A: set up the one central (bank) account, then import its statement.
// Deposits are auto-attributed to buildings (matched by description) and tagged
// as reimbursements, so each building's running tally in Dashboards moves toward
// settled. Formal reconciliation runs + a report view arrive in the next chunk.

import { useEffect, useState } from "react";
import { api, type Account, type Bank } from "../api";
import { ImportPanel } from "./ImportPanel";

export function ReconcilePanel() {
  const [central, setCentral] = useState<Account | null | undefined>(undefined); // undefined = loading
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getCentralAccount()
      .then((a) => setCentral(a))
      .catch((e: Error) => setError(e.message));
  }, []);

  if (error) {
    return (
      <div className="panel">
        <div className="panel-error">{error}</div>
      </div>
    );
  }
  if (central === undefined) {
    return (
      <div className="panel">
        <p className="muted">Loading…</p>
      </div>
    );
  }

  if (central === null) {
    return <CentralSetup onCreated={setCentral} />;
  }

  return (
    <>
      <div className="panel">
        <h2>Reconciliation</h2>
        <p className="panel-help">
          Your reimbursement account is <strong>{central.display_name}</strong>. Import its statement
          below — deposits are matched to a building by their description and tagged as reimbursements.
          Each building's <strong>running tally</strong> in <strong>Dashboards</strong> is then the
          signed sum of its charges minus reimbursements (negative = still owed to the family).
          Unmatched deposits land on <strong>Needs-Review</strong> for you to attribute by hand.
        </p>
      </div>
      <ImportPanel account={central} />
    </>
  );
}

function CentralSetup({ onCreated }: { onCreated: (a: Account) => void }) {
  const [banks, setBanks] = useState<Bank[]>([]);
  const [displayName, setDisplayName] = useState("Family Reimbursement");
  const [bank, setBank] = useState("generic");
  const [last4, setLast4] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listBanks().then(setBanks).catch(() => setBanks([]));
  }, []);

  async function create() {
    setBusy(true);
    setError(null);
    try {
      const acct = await api.createCentralAccount({
        display_name: displayName.trim(),
        bank,
        last4: last4.trim() || null,
      });
      onCreated(acct);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const hasGeneric = banks.some((b) => b.key === "generic");
  return (
    <div className="panel">
      <h2>Set up the reimbursement account</h2>
      <p className="panel-help">
        Reconciliation compares the credit-card charges you've imported against the reimbursements
        deposited into your central bank account. Create that account once, then import its statement.
        Pick <strong>Generic / Other</strong> unless your bank has a dedicated adapter.
      </p>

      {error && <div className="panel-error">{error}</div>}

      <div className="mapping-grid">
        <label className="mapping-field">
          <span>Account name <em className="req">*</em></span>
          <input value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </label>
        <label className="mapping-field">
          <span>Bank</span>
          <select value={bank} onChange={(e) => setBank(e.target.value)}>
            {!hasGeneric && <option value="generic">Generic / Other</option>}
            {banks.map((b) => (
              <option key={b.key} value={b.key}>
                {b.display}
              </option>
            ))}
          </select>
        </label>
        <label className="mapping-field">
          <span>Last 4 (optional)</span>
          <input value={last4} onChange={(e) => setLast4(e.target.value)} maxLength={4} placeholder="1234" />
        </label>
      </div>

      <div className="mapping-actions">
        <button onClick={create} disabled={busy || !displayName.trim()}>
          {busy ? "Creating…" : "Create reimbursement account"}
        </button>
      </div>
    </div>
  );
}
