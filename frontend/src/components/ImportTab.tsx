// The Import tab: one place for every statement upload, with a switch between
// the two kinds (decision 2026-10-08 UI overhaul). Credit-card statements and
// the reimbursement bank statement go through the same uploader, but they're
// processed differently (card charges → the categorizer; bank deposits →
// building attribution), so each mode has its own colour, icon and wording.
// The bank statement used to be imported from the Reconcile tab.

import { useEffect, useState } from "react";
import { api, type Account } from "../api";
import { ImportPanel } from "./ImportPanel";

type Mode = "cards" | "bank";

export function ImportTab({ initialMode = "cards" }: { initialMode?: Mode }) {
  const [mode, setMode] = useState<Mode>(initialMode);
  // undefined = loading; null = no reimbursement account set up yet.
  const [central, setCentral] = useState<Account | null | undefined>(undefined);

  useEffect(() => {
    api
      .getCentralAccount()
      .then(setCentral)
      .catch(() => setCentral(null));
  }, []);

  return (
    <div className="import-tab">
      <div className="mode-switch" role="tablist" aria-label="Statement type">
        <button
          role="tab"
          aria-selected={mode === "cards"}
          className={`mode-btn mode-cards${mode === "cards" ? " active" : ""}`}
          onClick={() => setMode("cards")}
        >
          💳 Credit-card statements
        </button>
        <button
          role="tab"
          aria-selected={mode === "bank"}
          className={`mode-btn mode-bank${mode === "bank" ? " active" : ""}`}
          onClick={() => setMode("bank")}
        >
          🏦 Reimbursement bank statement
        </button>
      </div>

      {mode === "cards" ? (
        <ImportPanel key="cards" hideHistoryAccountId={central?.id ?? null} />
      ) : central === undefined ? (
        <div className="panel">
          <p className="muted">Loading…</p>
        </div>
      ) : central === null ? (
        <div className="panel import-panel import-bank">
          <h2>🏦 Reimbursement bank statement</h2>
          <p className="panel-help">
            Set up the reimbursement account first: <strong>Accounts</strong> → "Reimbursement
            account". Its statement is then imported here.
          </p>
        </div>
      ) : (
        <ImportPanel key="bank" account={central} />
      )}
    </div>
  );
}
