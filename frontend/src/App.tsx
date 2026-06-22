// App shell.
//
// Flow after the SQLCipher DB is unlocked (slice 1A.1's PassphraseGate):
//   1. Ask the backend whether setup has been completed.
//   2. If not, show the SetupWizard (slice 1A.2 §F).
//   3. Once setup is done, show the main shell with a small nav.
//      Slice 1A.2 ships two surfaces: a placeholder "Workspace" landing page
//      and the Categories CRUD panel. The grid arrives in slice 1A.4.

import { useEffect, useState } from "react";
import { PassphraseGate } from "./components/PassphraseGate";
import { SetupWizard } from "./components/SetupWizard";
import { CategoriesPanel } from "./components/CategoriesPanel";
import { AccountsPanel } from "./components/AccountsPanel";
import { ImportPanel } from "./components/ImportPanel";
import { HistoricalPanel } from "./components/HistoricalPanel";
import { RulesPanel } from "./components/RulesPanel";
import { DashboardsPanel } from "./components/DashboardsPanel";
import { ReconcilePanel } from "./components/ReconcilePanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { TransactionsGrid } from "./components/TransactionsGrid";
import { api, type SetupStatus } from "./api";

export function App() {
  return (
    <PassphraseGate>
      <PostUnlockShell />
    </PassphraseGate>
  );
}

function PostUnlockShell() {
  const [setupStatus, setSetupStatus] = useState<SetupStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.setupStatus().then(setSetupStatus).catch((e: Error) => setError(e.message));
  }, []);

  if (error) return <div className="shell"><div className="content"><p className="muted">{error}</p></div></div>;
  if (setupStatus === null) return <div className="shell"><div className="content"><p className="muted">Loading…</p></div></div>;

  if (!setupStatus.completed) {
    return (
      <SetupWizard
        onComplete={() => api.setupStatus().then(setSetupStatus)}
      />
    );
  }

  return <MainShell />;
}

type View =
  | "workspace"
  | "import"
  | "historical"
  | "accounts"
  | "rules"
  | "dashboards"
  | "reconcile"
  | "categories"
  | "settings";

function MainShell() {
  const [view, setView] = useState<View>("workspace");
  const [locking, setLocking] = useState(false);

  async function handleLock() {
    setLocking(true);
    try {
      await api.lock();
      window.location.reload();
    } finally {
      setLocking(false);
    }
  }

  return (
    <div className="shell">
      <header className="topnav">
        <span className="brand">Reconciling Tool</span>
        <nav className="navlinks">
          <button
            className={view === "workspace" ? "navlink active" : "navlink"}
            onClick={() => setView("workspace")}
          >
            Workspace
          </button>
          <button
            className={view === "import" ? "navlink active" : "navlink"}
            onClick={() => setView("import")}
          >
            Import
          </button>
          <button
            className={view === "historical" ? "navlink active" : "navlink"}
            onClick={() => setView("historical")}
          >
            Historical
          </button>
          <button
            className={view === "accounts" ? "navlink active" : "navlink"}
            onClick={() => setView("accounts")}
          >
            Accounts
          </button>
          <button
            className={view === "rules" ? "navlink active" : "navlink"}
            onClick={() => setView("rules")}
          >
            Rules
          </button>
          <button
            className={view === "dashboards" ? "navlink active" : "navlink"}
            onClick={() => setView("dashboards")}
          >
            Dashboards
          </button>
          <button
            className={view === "reconcile" ? "navlink active" : "navlink"}
            onClick={() => setView("reconcile")}
          >
            Reconcile
          </button>
          <button
            className={view === "categories" ? "navlink active" : "navlink"}
            onClick={() => setView("categories")}
          >
            Categories
          </button>
          <button
            className={view === "settings" ? "navlink active" : "navlink"}
            onClick={() => setView("settings")}
          >
            Settings
          </button>
        </nav>
        <span className="phase">phase 2 — reconciliation</span>
        <button onClick={handleLock} disabled={locking} className="lock-btn">
          {locking ? "..." : "Lock"}
        </button>
      </header>
      <main className={view === "workspace" ? "content content-grid" : "content"}>
        {/* Workspace + Rules stay mounted (hidden when inactive) so their
            filters / search text / in-progress edits survive tabbing away;
            each refreshes its data when shown again. */}
        <div style={{ display: view === "workspace" ? "contents" : "none" }}>
          <TransactionsGrid active={view === "workspace"} />
        </div>
        {view === "import" && <ImportPanel />}
        {view === "historical" && <HistoricalPanel />}
        {view === "accounts" && <AccountsPanel />}
        {view === "categories" && <CategoriesPanel />}
        {view === "dashboards" && <DashboardsPanel active={view === "dashboards"} />}
        {view === "reconcile" && <ReconcilePanel />}
        {view === "settings" && <SettingsPanel active={view === "settings"} />}
        <div style={{ display: view === "rules" ? undefined : "none" }}>
          <RulesPanel active={view === "rules"} />
        </div>
      </main>
    </div>
  );
}
