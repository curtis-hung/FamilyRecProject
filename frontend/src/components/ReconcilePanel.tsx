// Reconciliation (Phase 2) — the central reimbursement account.
//
// Chunk A: set up the one central (bank) account, then import its statement.
// Deposits are auto-attributed to buildings (matched by description) and tagged
// as reimbursements, so each building's running tally in Dashboards moves toward
// settled. Formal reconciliation runs + a report view arrive in the next chunk.

import { useEffect, useState } from "react";
import {
  api,
  formatCents,
  type Account,
  type Bank,
  type ReconDrillTxn,
  type ReconRunDetail,
  type ReconRunSummary,
} from "../api";
import { ImportPanel } from "./ImportPanel";

function isoToday(): string {
  return new Date().toISOString().slice(0, 10);
}
function isoDaysAgo(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
}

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
      <ReconciliationRuns />
    </>
  );
}

// ─── Reconciliation runs + report (chunk B) ────────────────────────────────────

function statusLabel(e: { status: string; outstanding_cents: number }): string {
  if (e.status === "settled") return "settled";
  if (e.status === "overpaid") return `overpaid ${formatCents(-e.outstanding_cents)}`;
  return `${formatCents(e.outstanding_cents)} owed`;
}

function ReconciliationRuns() {
  const [runs, setRuns] = useState<ReconRunSummary[] | null>(null);
  const [start, setStart] = useState(isoDaysAgo(90));
  const [end, setEnd] = useState(isoToday());
  const [detail, setDetail] = useState<ReconRunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function loadRuns() {
    api.listReconRuns().then(setRuns).catch((e: Error) => setError(e.message));
  }
  useEffect(loadRuns, []);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const d = await api.createReconRun({ window_start: start, window_end: end });
      setDetail(d);
      loadRuns();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function view(id: number) {
    setError(null);
    try {
      setDetail(await api.getReconRun(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function remove(id: number) {
    if (!window.confirm("Delete this reconciliation run?")) return;
    setError(null);
    try {
      await api.deleteReconRun(id);
      if (detail?.id === id) setDetail(null);
      loadRuns();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <div className="panel">
      <h2>Reconciliation runs</h2>
      <p className="panel-help">
        Pick a window and reconcile: for each building, we total the charges you've imported against
        the reimbursements deposited, and show what's still <strong>outstanding</strong> (owed to the
        family). Runs are saved so you can revisit them.
      </p>

      {error && <div className="panel-error">{error}</div>}

      <div className="recon-runform">
        <label className="mapping-field">
          <span>From</span>
          <input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label className="mapping-field">
          <span>To</span>
          <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <button onClick={run} disabled={busy || !start || !end}>
          {busy ? "Running…" : "Run reconciliation"}
        </button>
      </div>

      {runs && runs.length > 0 && (
        <table className="ctable recon-runs">
          <thead>
            <tr>
              <th>Window</th>
              <th className="num">Buildings</th>
              <th className="num">Outstanding</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id} className={detail?.id === r.id ? "active" : ""}>
                <td>
                  {r.window_start} → {r.window_end}
                </td>
                <td className="num">{r.entity_count}</td>
                <td className="num">{formatCents(r.total_outstanding_cents)}</td>
                <td className="actions">
                  <button className="ghost" onClick={() => view(r.id)}>
                    View
                  </button>
                  <button className="ghost" onClick={() => remove(r.id)}>
                    Delete
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {detail && <RunReport detail={detail} />}
    </div>
  );
}

function RunReport({ detail }: { detail: ReconRunDetail }) {
  return (
    <div className="recon-report">
      <h3>
        {detail.window_start} → {detail.window_end}
        <span className="muted">
          {" "}
          · total outstanding {formatCents(detail.total_outstanding_cents)}
        </span>
      </h3>
      {detail.entities.length === 0 ? (
        <p className="muted">No building activity in this window.</p>
      ) : (
        <table className="ctable">
          <thead>
            <tr>
              <th></th>
              <th>Building</th>
              <th className="num">Charges</th>
              <th className="num">Reimbursed</th>
              <th className="num">Outstanding</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {detail.entities.map((e) => (
              <EntityRow key={e.cost_center_id} runId={detail.id} entity={e} />
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function EntityRow({
  runId,
  entity,
}: {
  runId: number;
  entity: ReconRunDetail["entities"][number];
}) {
  const [open, setOpen] = useState(false);
  const [txns, setTxns] = useState<ReconDrillTxn[] | null>(null);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next && txns === null) {
      try {
        setTxns(await api.reconEntityTransactions(runId, entity.cost_center_id));
      } catch {
        setTxns([]);
      }
    }
  }

  return (
    <>
      <tr className={`recon-entity status-${entity.status}`}>
        <td>
          <button className="ghost recon-expand" onClick={toggle} aria-label="Toggle details">
            {open ? "▾" : "▸"}
          </button>
        </td>
        <td>{entity.name}</td>
        <td className="num">{formatCents(entity.charges_cents)}</td>
        <td className="num">{formatCents(entity.reimbursements_cents)}</td>
        <td className="num">{formatCents(entity.outstanding_cents)}</td>
        <td>
          <span className={`recon-badge recon-${entity.status}`}>{statusLabel(entity)}</span>
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={6} className="recon-drill">
            {txns === null ? (
              <span className="muted">Loading…</span>
            ) : txns.length === 0 ? (
              <span className="muted">No transactions.</span>
            ) : (
              <table className="ctable">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Description</th>
                    <th>Account</th>
                    <th>Kind</th>
                    <th className="num">Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {txns.map((t) => (
                    <tr key={t.id}>
                      <td>{t.posted_date}</td>
                      <td>{t.merchant ?? t.description_raw}</td>
                      <td>{t.account_display_name}</td>
                      <td>{t.kind}</td>
                      <td className={`num ${t.amount_cents < 0 ? "neg" : "pos"}`}>
                        {formatCents(t.amount_cents)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </td>
        </tr>
      )}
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
