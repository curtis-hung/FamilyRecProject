// The transactions grid — the daily workspace (slice 1A.4).
//
// AG Grid Community renders every imported transaction. The operator's loop:
// look at the red/yellow review queue, fix Category / Cost-center cells inline
// (single-click → dropdown), or multi-select and bulk-apply. Every edit goes
// through the manual-override backend path (PATCH /api/transactions/{id} or
// /bulk), which stamps the axis manual_user / green and writes an audit event.
//
// Server-side concerns deferred to a later slice (noted in current-status):
// AG Grid's infinite/server row model for >5k rows (we load up to 1000 here),
// the per-transaction "why?" side panel (1A.6), and group-by.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AgGridReact } from "ag-grid-react";
import {
  colorSchemeDark,
  themeQuartz,
  type CellValueChangedEvent,
  type ColDef,
  type ICellRendererParams,
  type SelectionChangedEvent,
} from "ag-grid-community";
import { SearchSelectEditor } from "./SearchSelectEditor";
import {
  api,
  formatCents,
  type Account,
  type Category,
  type CostCenter,
  type FlagColor,
  type FlagCounts,
  type FlagView,
  type Transaction,
} from "../api";

// Local date → "YYYY-MM-DD" (avoids the UTC shift of toISOString for date-only).
function isoDate(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate(),
  ).padStart(2, "0")}`;
}

const gridTheme = themeQuartz.withPart(colorSchemeDark).withParams({
  accentColor: "#4f8cff",
  backgroundColor: "#15181f",
  foregroundColor: "#e6e9ef",
  headerBackgroundColor: "#1a1e26",
  borderColor: "#2a2f3a",
  fontFamily: "inherit",
  fontSize: 13,
});

function FlagCell(params: ICellRendererParams<Transaction, FlagColor>) {
  const v = params.value ?? "green";
  return <span className={`flag-pill flag-${v}`} title={v} />;
}

function KindCell(params: ICellRendererParams<Transaction, string>) {
  const v = params.value;
  if (!v) return null;
  return <span className={`kind-badge kind-${v}`}>{v === "business" ? "Business" : "Personal"}</span>;
}

export function TransactionsGrid({ active = true }: { active?: boolean }) {
  const [rows, setRows] = useState<Transaction[] | null>(null);
  const [counts, setCounts] = useState<FlagCounts | null>(null);
  const [view, setView] = useState<FlagView>("review");
  const [categories, setCategories] = useState<Category[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [accountFilter, setAccountFilter] = useState<number | "all">("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<string | null>(null);
  const gridRef = useRef<AgGridReact<Transaction>>(null);

  // name → id maps for committing inline dropdown edits.
  const catByName = useMemo(() => new Map(categories.map((c) => [c.name, c.id])), [categories]);
  const ccByName = useMemo(() => new Map(costCenters.map((c) => [c.name, c.id])), [costCenters]);

  // Server-side filters shared by the list and the flag-dock counts, so the
  // dock always reflects the account + date range you're looking at.
  const filters = useMemo(
    () => ({
      account_id: accountFilter === "all" ? undefined : accountFilter,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
    }),
    [accountFilter, dateFrom, dateTo],
  );

  const loadRows = useCallback(async () => {
    const [list, fc] = await Promise.all([
      api.listTransactions({ flag: view, limit: 1000, ...filters }),
      api.flagCounts(filters),
    ]);
    setRows(list.rows);
    setCounts(fc);
  }, [view, filters]);

  // Load + refresh whenever the grid is the active tab. The grid stays mounted
  // while you're on other tabs, so the filters / search / column state below are
  // preserved; coming back re-fetches rows (to pick up new imports) and the
  // reference data (so the account tabs and editor dropdowns stay current).
  useEffect(() => {
    if (!active) return;
    Promise.all([
      api.listCategories({ include_sentinels: true, only_active: true }),
      api.listCostCenters({ include_sentinels: true, only_active: true }),
      api.listAccounts({ only_active: true }),
    ])
      .then(([cats, ccs, accts]) => {
        setCategories(cats);
        setCostCenters(ccs);
        setAccounts(accts);
      })
      .catch((e: Error) => setError(e.message));
  }, [active]);

  useEffect(() => {
    if (active) loadRows().catch((e: Error) => setError(e.message));
  }, [active, loadRows]);

  function applyDatePreset(kind: "30d" | "mtd" | "ytd") {
    const today = new Date();
    let from = today;
    if (kind === "30d") {
      from = new Date(today);
      from.setDate(from.getDate() - 30);
    } else if (kind === "mtd") {
      from = new Date(today.getFullYear(), today.getMonth(), 1);
    } else {
      from = new Date(today.getFullYear(), 0, 1);
    }
    setDateFrom(isoDate(from));
    setDateTo(isoDate(today));
  }

  async function onCellValueChanged(e: CellValueChangedEvent<Transaction>) {
    const field = e.colDef.field;
    setError(null);
    try {
      let updated: Transaction | null = null;
      if (field === "category_name") {
        const id = catByName.get(e.newValue);
        if (id && id !== e.data.category_id) {
          updated = await api.overrideTransaction(e.data.id, { category_id: id });
        }
      } else if (field === "cost_center_name") {
        const id = ccByName.get(e.newValue);
        if (id && id !== e.data.cost_center_id) {
          updated = await api.overrideTransaction(e.data.id, { cost_center_id: id });
        }
      }
      if (updated) {
        const u = updated;
        setRows((rs) => (rs ? rs.map((r) => (r.id === u.id ? u : r)) : rs));
        setCounts(await api.flagCounts(filters));
      } else {
        // No-op edit (same value) — revert the cell display.
        setRows((rs) => (rs ? [...rs] : rs));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      // Reload to discard the optimistic cell change.
      loadRows().catch(() => {});
    }
  }

  const columnDefs = useMemo<ColDef<Transaction>[]>(
    () => [
      {
        headerName: "",
        field: "flag_color_effective",
        cellRenderer: FlagCell,
        width: 64,
        filter: false,
        sortable: true,
        cellClass: "flag-cell",
      },
      { headerName: "Date", field: "posted_date", width: 120 },
      {
        headerName: "Account",
        colId: "account",
        width: 180,
        valueGetter: (p) =>
          p.data
            ? `${p.data.account_display_name}${p.data.account_last4 ? ` ••${p.data.account_last4}` : ""}`
            : "",
        tooltipValueGetter: (p) =>
          p.data && p.data.account_bank ? `${p.data.account_bank}` : "",
      },
      { headerName: "Merchant", field: "merchant", width: 170 },
      { headerName: "Description", field: "description_raw", flex: 1, minWidth: 200 },
      {
        headerName: "Amount",
        field: "amount_cents",
        width: 120,
        type: "rightAligned",
        filter: "agNumberColumnFilter",
        valueFormatter: (p) => (p.value == null ? "" : formatCents(p.value as number)),
        cellClass: (p) => `amt ${((p.value as number) ?? 0) < 0 ? "neg" : "pos"}`,
      },
      {
        headerName: "Category",
        field: "category_name",
        width: 150,
        editable: true,
        cellEditor: SearchSelectEditor,
        cellEditorParams: { values: categories.map((c) => c.name) },
        cellEditorPopup: true,
        cellClass: "editable-cell",
        // Let the editor own Enter / arrows while it's open (otherwise AG Grid
        // would stop the edit on Enter before the editor commits the suggestion).
        suppressKeyboardEvent: (p) =>
          !!p.editing && ["Enter", "ArrowUp", "ArrowDown"].includes(p.event.key),
      },
      {
        headerName: "Cost center",
        field: "cost_center_name",
        width: 160,
        editable: true,
        cellEditor: SearchSelectEditor,
        cellEditorParams: { values: costCenters.map((c) => c.name) },
        cellEditorPopup: true,
        cellClass: "editable-cell",
        suppressKeyboardEvent: (p) =>
          !!p.editing && ["Enter", "ArrowUp", "ArrowDown"].includes(p.event.key),
      },
      {
        headerName: "Type",
        field: "cost_center_kind",
        width: 110,
        cellRenderer: KindCell,
      },
    ],
    [categories, costCenters],
  );

  const defaultColDef = useMemo<ColDef<Transaction>>(
    () => ({ sortable: true, resizable: true, filter: true, floatingFilter: true }),
    [],
  );

  async function applyBulk(patch: { category_id?: number; cost_center_id?: number }) {
    setError(null);
    try {
      await api.bulkOverride(selectedIds, patch);
      gridRef.current?.api.deselectAll();
      setSelectedIds([]);
      await loadRows();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  return (
    <div className="grid-workspace">
      <FlagDock counts={counts} view={view} onView={setView} />

      <div className="account-tabs">
        <button
          className={accountFilter === "all" ? "acct-tab active" : "acct-tab"}
          onClick={() => setAccountFilter("all")}
        >
          All accounts
        </button>
        {accounts.map((a) => (
          <button
            key={a.id}
            className={accountFilter === a.id ? "acct-tab active" : "acct-tab"}
            onClick={() => setAccountFilter(a.id)}
          >
            {a.display_name}
            {a.last4 ? ` ••${a.last4}` : ""}
          </button>
        ))}
      </div>

      <div className="grid-toolbar">
        <div className="date-range">
          <label>
            From
            <input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
          </label>
          <label>
            To
            <input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
          </label>
          <button className="ghost" onClick={() => applyDatePreset("30d")}>
            Last 30 days
          </button>
          <button className="ghost" onClick={() => applyDatePreset("mtd")}>
            This month
          </button>
          <button className="ghost" onClick={() => applyDatePreset("ytd")}>
            This year
          </button>
          {(dateFrom || dateTo) && (
            <button
              className="ghost"
              onClick={() => {
                setDateFrom("");
                setDateTo("");
              }}
            >
              Clear dates
            </button>
          )}
        </div>
        <input
          className="grid-search"
          placeholder="Search loaded rows…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <span className="muted">
          {rows ? `${rows.length} shown` : "…"}
          {counts ? ` · ${counts.total} total` : ""}
        </span>
        <button className="ghost" onClick={() => loadRows().catch(() => {})}>
          Refresh
        </button>
      </div>

      {error && <div className="panel-error">{error}</div>}

      {rows && rows.length === 0 ? (
        <div className="grid-empty">
          <p>No transactions in this view.</p>
          <p className="muted">
            {view === "review"
              ? "Nothing needs review here. Switch to “All”, or import a statement under Import."
              : "Import a statement under Import to get started."}
          </p>
        </div>
      ) : (
        <div className="grid-shell">
          <AgGridReact<Transaction>
            ref={gridRef}
            theme={gridTheme}
            rowData={rows ?? []}
            columnDefs={columnDefs}
            defaultColDef={defaultColDef}
            getRowId={(p) => String(p.data.id)}
            quickFilterText={search}
            singleClickEdit
            stopEditingWhenCellsLoseFocus
            rowSelection={{ mode: "multiRow", checkboxes: true, headerCheckbox: true, enableClickSelection: false }}
            onSelectionChanged={(e: SelectionChangedEvent<Transaction>) =>
              setSelectedIds(e.api.getSelectedRows().map((r) => r.id))
            }
            onCellValueChanged={onCellValueChanged}
            animateRows
          />
        </div>
      )}

      {selectedIds.length >= 2 && (
        <BulkToolbar
          count={selectedIds.length}
          categories={categories}
          costCenters={costCenters}
          onApply={applyBulk}
          onClear={() => {
            gridRef.current?.api.deselectAll();
            setSelectedIds([]);
          }}
        />
      )}
    </div>
  );
}

// ─── Flag dock (transaction-level skeleton) ─────────────────────────────────────

const FLAG_TIP: Record<"red" | "yellow" | "green", string> = {
  red: "Red — needs a decision: no category yet, or we don't know if it's personal or business (Needs-Review). Click to see just these.",
  yellow:
    "Yellow — a to-do: partly sorted (personal but no specific person, or business but no building), or an inferred tag worth a glance. Click to see just these.",
  green: "Green — fully sorted; no action needed. Click to see just these.",
};

function FlagDock({
  counts,
  view,
  onView,
}: {
  counts: FlagCounts | null;
  view: FlagView;
  onView: (v: FlagView) => void;
}) {
  const countFor = (k: "red" | "yellow" | "green") => (counts ? counts[k] : "–");
  return (
    <div className="flag-dock">
      <span className="flag-dock-label">Flags</span>
      {(["red", "yellow", "green"] as const).map((k) => (
        <button
          key={k}
          className={`dock-count ${k}${view === k ? " active" : ""}`}
          title={FLAG_TIP[k]}
          onClick={() => onView(k)}
        >
          <span className={`flag-pill flag-${k}`} /> {countFor(k)} {k}
        </button>
      ))}
      <span className="dock-divider" />
      <button
        className={`preset${view === "review" ? " active" : ""}`}
        title="Your daily queue: everything that's yellow or red."
        onClick={() => onView("review")}
      >
        Review
      </button>
      <button
        className={`preset${view === "all" ? " active" : ""}`}
        title="Every transaction, regardless of flag."
        onClick={() => onView("all")}
      >
        All
      </button>
    </div>
  );
}

// ─── Bulk-apply toolbar ─────────────────────────────────────────────────────────

function BulkToolbar({
  count,
  categories,
  costCenters,
  onApply,
  onClear,
}: {
  count: number;
  categories: Category[];
  costCenters: CostCenter[];
  onApply: (patch: { category_id?: number; cost_center_id?: number }) => void;
  onClear: () => void;
}) {
  const [catId, setCatId] = useState("");
  const [ccId, setCcId] = useState("");
  const canApply = catId !== "" || ccId !== "";

  function apply() {
    const patch: { category_id?: number; cost_center_id?: number } = {};
    if (catId) patch.category_id = Number(catId);
    if (ccId) patch.cost_center_id = Number(ccId);
    if (catId || ccId) onApply(patch);
    setCatId("");
    setCcId("");
  }

  return (
    <div className="bulk-toolbar">
      <span className="bulk-count">{count} selected</span>
      <label>
        Category
        <select value={catId} onChange={(e) => setCatId(e.target.value)}>
          <option value="">— leave —</option>
          {categories.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Cost center
        <select value={ccId} onChange={(e) => setCcId(e.target.value)}>
          <option value="">— leave —</option>
          {costCenters.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </label>
      <button disabled={!canApply} onClick={apply}>
        Apply to {count}
      </button>
      <button className="ghost" onClick={onClear}>
        Clear
      </button>
    </div>
  );
}
