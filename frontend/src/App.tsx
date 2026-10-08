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
import { CostCentersPanel } from "./components/CostCentersPanel";
import { AccountsPanel } from "./components/AccountsPanel";
import { ImportTab } from "./components/ImportTab";
import { HistoricalPanel } from "./components/HistoricalPanel";
import { RulesPanel } from "./components/RulesPanel";
import { DashboardsPanel } from "./components/DashboardsPanel";
import { ReconcilePanel } from "./components/ReconcilePanel";
import { SettingsPanel } from "./components/SettingsPanel";
import { TransactionsGrid } from "./components/TransactionsGrid";
import { api, type SetupStatus } from "./api";
import { ConfirmHost } from "./components/common/confirm";

export function App() {
  return (
    <>
      <PassphraseGate>
        <PostUnlockShell />
      </PassphraseGate>
      {/* In-app "are you sure?" for every screen (common/confirm.tsx). */}
      <ConfirmHost />
    </>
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
  | "entities"
  | "rules"
  | "dashboards"
  | "reconcile"
  | "categories"
  | "settings";

// Two-level nav: the daily/frequent surfaces on the primary row; configuration
// ("Set up") and the dev/training tool on a de-emphasized secondary row. Keeps
// every tab one click away while giving the operator a clear hierarchy.
const PRIMARY_TABS: { view: View; label: string }[] = [
  { view: "workspace", label: "Workspace" },
  { view: "import", label: "Import" },
  { view: "dashboards", label: "Dashboards" },
  { view: "reconcile", label: "Reconcile" },
];
const SETUP_TABS: { view: View; label: string }[] = [
  { view: "entities", label: "People & Buildings" },
  { view: "accounts", label: "Accounts" },
  { view: "categories", label: "Categories" },
  { view: "rules", label: "Rules" },
];
const DEV_TABS: { view: View; label: string }[] = [{ view: "historical", label: "Historical" }];

function NavButton({
  view,
  current,
  onSelect,
  children,
}: {
  view: View;
  current: View;
  onSelect: (v: View) => void;
  children: string;
}) {
  return (
    <button
      className={current === view ? "navlink active" : "navlink"}
      aria-current={current === view ? "page" : undefined}
      onClick={() => onSelect(view)}
    >
      {children}
    </button>
  );
}

// The last tab is remembered per browser (a convenience only — storage can be
// unavailable, so every access is guarded and falls back to the Workspace).
const VIEW_KEY = "recon.view";
const VIEWS: View[] = [...PRIMARY_TABS, ...SETUP_TABS, ...DEV_TABS].map((t) => t.view).concat("settings");
function loadView(): View {
  try {
    const v = window.localStorage.getItem(VIEW_KEY) as View | null;
    return v && VIEWS.includes(v) ? v : "workspace";
  } catch {
    return "workspace";
  }
}

function MainShell() {
  const [view, setViewState] = useState<View>(loadView);
  const setView = (v: View) => {
    setViewState(v);
    try {
      window.localStorage.setItem(VIEW_KEY, v);
    } catch {
      /* storage unavailable — fine, it just won't be remembered */
    }
  };
  const [locking, setLocking] = useState(false);
  // Which kind of statement the Import tab opens on (Reconcile links to "bank").
  const [importMode, setImportMode] = useState<"cards" | "bank">("cards");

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
        <div className="topnav-row topnav-primary">
          <span className="brand">Reconciling Tool</span>
          <nav className="navlinks" aria-label="Primary">
            {PRIMARY_TABS.map((t) => (
              <NavButton key={t.view} view={t.view} current={view} onSelect={setView}>
                {t.label}
              </NavButton>
            ))}
          </nav>
          <span className="topnav-spacer" />
          <NavButton view="settings" current={view} onSelect={setView}>
            Settings
          </NavButton>
          <button onClick={handleLock} disabled={locking} className="lock-btn">
            {locking ? "..." : "Lock"}
          </button>
        </div>
        <div className="topnav-row topnav-secondary">
          <span className="navgroup-label">Set up</span>
          <nav className="navlinks" aria-label="Setup">
            {SETUP_TABS.map((t) => (
              <NavButton key={t.view} view={t.view} current={view} onSelect={setView}>
                {t.label}
              </NavButton>
            ))}
          </nav>
          <span className="navgroup-divider" aria-hidden="true" />
          <span className="navgroup-label navgroup-label-dev">Dev / trainer</span>
          <nav className="navlinks" aria-label="Developer tools">
            {DEV_TABS.map((t) => (
              <NavButton key={t.view} view={t.view} current={view} onSelect={setView}>
                {t.label}
              </NavButton>
            ))}
          </nav>
        </div>
      </header>
      <main className={view === "workspace" ? "content content-grid" : "content"}>
        {/* Workspace + Rules stay mounted (hidden when inactive) so their
            filters / search text / in-progress edits survive tabbing away;
            each refreshes its data when shown again. */}
        <div style={{ display: view === "workspace" ? "contents" : "none" }}>
          <TransactionsGrid active={view === "workspace"} />
        </div>
        {view === "import" && <ImportTab key={importMode} initialMode={importMode} />}
        {view === "historical" && <HistoricalPanel />}
        {view === "accounts" && <AccountsPanel />}
        {view === "entities" && <CostCentersPanel />}
        {view === "categories" && <CategoriesPanel />}
        {view === "dashboards" && <DashboardsPanel active={view === "dashboards"} />}
        {view === "reconcile" && (
          <ReconcilePanel
            onImportStatement={() => {
              setImportMode("bank");
              setView("import");
            }}
          />
        )}
        {view === "settings" && <SettingsPanel active={view === "settings"} />}
        <div style={{ display: view === "rules" ? undefined : "none" }}>
          <RulesPanel active={view === "rules"} />
        </div>
      </main>
    </div>
  );
}
