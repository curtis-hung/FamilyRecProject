// The Import tab: one place for every statement upload, with a switch between
// the two kinds (decision 2026-10-08 UI overhaul). Credit-card statements and
// the reimbursement bank statement go through the same uploader, but they're
// processed differently (card charges → the categorizer; bank deposits →
// building attribution), so each mode has its own colour, icon and wording.
// The bank statement used to be imported from the Reconcile tab; the coverage
// timeline used to live on the Accounts tab. Every statement concern is here now.

import { useEffect, useState } from "react";
import { api, type Account, type CoverageResponse } from "../api";
import { CoverageTimeline } from "./CoverageTimeline";
import { ImportPanel } from "./ImportPanel";

type Mode = "cards" | "bank";

export function ImportTab({ initialMode = "cards" }: { initialMode?: Mode }) {
  const [mode, setMode] = useState<Mode>(initialMode);
  // undefined = loading; null = no reimbursement account set up yet.
  const [central, setCentral] = useState<Account | null | undefined>(undefined);
  const [coverage, setCoverage] = useState<CoverageResponse | null>(null);
  const loadCoverage = () => {
    api
      .coverage()
      .then(setCoverage)
      .catch(() => setCoverage(null));
  };

  useEffect(() => {
    api
      .getCentralAccount()
      .then(setCentral)
      .catch(() => setCentral(null));
    loadCoverage();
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
        <ImportPanel key="cards" hideHistoryAccountId={central?.id ?? null} onImported={loadCoverage} />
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
        <ImportPanel key="bank" account={central} onImported={loadCoverage} />
      )}

      {coverage && coverage.accounts.length > 0 && (
        <div className="panel import-coverage">
          <h2>Statement coverage</h2>
          <p className="panel-help">
            Which dates each account has statements for. Solid bars are covered; red breaks are gaps
            with no statement (a reconciliation over a gap asks before running).
          </p>
          <CoverageTimeline coverage={coverage} />
        </div>
      )}
    </div>
  );
}
