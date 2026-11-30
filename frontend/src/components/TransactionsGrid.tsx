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
import { TransactionPanel } from "./TransactionPanel";
import {
  api,
  formatCents,
  type Account,
  type Category,
  type CostCenter,
  type DockData,
  type FlagColor,
  type FlagCounts,
  type FlagView,
  type Transaction,
} from "../api";
import { balanceWords } from "./common/Balance";
import { askConfirm } from "./common/confirm";

// Local date → "YYYY-MM-DD" (avoids the UTC shift of toISOString for date-only).
function isoDate(d: Date): string {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(
    d.getDate(),
  ).padStart(2, "0")}`;
}

// Build the grid theme from the CSS design tokens so it can't silently desync
// from the rest of the app when :root changes (computed once per mount).
function buildGridTheme() {
  const css = getComputedStyle(document.documentElement);
  const tok = (name: string, fallback: string) => css.getPropertyValue(name).trim() || fallback;
  return themeQuartz.withPart(colorSchemeDark).withParams({
    accentColor: tok("--accent", "#4f8cff"),
    backgroundColor: tok("--bg", "#0f1115"),
    foregroundColor: tok("--text", "#e6e9ef"),
    headerBackgroundColor: tok("--panel", "#1a1e26"),
    borderColor: tok("--border", "#2a2f3a"),
    fontFamily: "inherit",
    fontSize: 13,
  });
}

// Workspace row-height ("zoom"): drag the toolbar handle up/down to resize every
// row; the choice is saved per browser. Text stays 13px — this is a density
// control (fit more rows / read more easily), not a full page zoom.
const ROW_HEIGHT_KEY = "workspace.rowHeight";
const DEFAULT_ROW_HEIGHT = 42;
const MIN_ROW_HEIGHT = 28;
const MAX_ROW_HEIGHT = 80;

function loadRowHeight(): number {
  const v = Number(localStorage.getItem(ROW_HEIGHT_KEY));
  return v >= MIN_ROW_HEIGHT && v <= MAX_ROW_HEIGHT ? v : DEFAULT_ROW_HEIGHT;
}

function FlagCell(params: ICellRendererParams<Transaction, FlagColor>) {
  const v = params.value ?? "green";
  return <span className={`flag-pill flag-${v}`} title={v} />;
}

function KindCell(params: ICellRendererParams<Transaction, string>) {
  const v = params.value;
  if (!v) return null;
  // "Needs-Review" (a fixed, unrenameable placeholder) means personal vs business
  // isn't decided yet — e.g. a reimbursement-account deposit not yet assigned.
  // It's filed as personal internally, but calling it "Personal" misled.
  if (params.data?.cost_center_name === "Needs-Review") {
    return <span className="kind-badge kind-review">Needs review</span>;
  }
  return <span className={`kind-badge kind-${v}`}>{v === "business" ? "Business" : "Personal"}</span>;
}

// Longest common substring of two strings (DP).
function lcs2(a: string, b: string): string {
  let best = "";
  const dp = new Array(b.length + 1).fill(0);
  for (let i = 1; i <= a.length; i++) {
    let prev = 0;
    for (let j = 1; j <= b.length; j++) {
      const tmp = dp[j];
      if (a[i - 1] === b[j - 1]) {
        dp[j] = prev + 1;
        if (dp[j] > best.length) best = a.slice(i - dp[j], i);
      } else {
        dp[j] = 0;
      }
      prev = tmp;
    }
  }
  return best;
}

// The shared merchant pattern across selected rows for "save as a rule", or null
// if there isn't a clean one (≥3 chars after trimming stray punctuation).
function commonMerchantPattern(merchants: string[]): string | null {
  if (merchants.length < 2) return null;
  let acc = merchants[0];
  for (let i = 1; i < merchants.length && acc; i++) acc = lcs2(acc, merchants[i]);
  const clean = acc.trim().replace(/^[^a-z0-9]+|[^a-z0-9]+$/gi, "");
  return clean.length >= 3 ? clean : null;
}

// Collapse to one row per merchant (matching the backend's merchant key:
// lowercased, whitespace-collapsed). Rows with no merchant can't be deduped, so
// each is kept. Used by the "Unique merchants" view so you can Ask AI once per
// merchant instead of once per transaction.
function dedupeByMerchant(rows: Transaction[]): Transaction[] {
  const seen = new Set<string>();
  const out: Transaction[] = [];
  for (const r of rows) {
    const key = (r.merchant ?? "").trim().toLowerCase().replace(/\s+/g, " ");
    if (!key) {
      out.push(r);
      continue;
    }
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(r);
  }
  return out;
}

function WhyCell(params: ICellRendererParams<Transaction>) {
  const onWhy = (params.context as { onWhy?: (id: number) => void })?.onWhy;
  return (
    <button
      className="why-btn"
      title="Why is this tagged this way?"
      onClick={() => params.data && onWhy?.(params.data.id)}
    >
      ⓘ
    </button>
  );
}

export function TransactionsGrid({ active = true }: { active?: boolean }) {
  const gridTheme = useMemo(() => buildGridTheme(), []);
  const [rows, setRows] = useState<Transaction[] | null>(null);
  const [counts, setCounts] = useState<FlagCounts | null>(null);
  const [view, setView] = useState<FlagView>("review");
  const [categories, setCategories] = useState<Category[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [accounts, setAccounts] = useState<Account[]>([]);
  // The central reimbursement account is excluded from the credit-card list, but
  // its deposits still live in the grid — surface it as its own tab so they're
  // findable and assignable (which is how the deposit→building map is taught).
  const [central, setCentral] = useState<Account | null>(null);
  const [accountFilter, setAccountFilter] = useState<number | "all">("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [search, setSearch] = useState("");
  const [uniqueMerchants, setUniqueMerchants] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [whyId, setWhyId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [dock, setDock] = useState<DockData | null>(null);
  const [dockOpen, setDockOpen] = useState(false);
  const [costCenterFilter, setCostCenterFilter] = useState<number | null>(null);
  const [aiProgress, setAiProgress] = useState<{ done: number; total: number } | null>(null);
  const cancelAiRef = useRef(false);
  const gridRef = useRef<AgGridReact<Transaction>>(null);
  const gridContext = useMemo(() => ({ onWhy: (id: number) => setWhyId(id) }), []);

  // Row height ("zoom"): drag the toolbar handle up/down to resize rows.
  const [rowHeight, setRowHeight] = useState<number>(loadRowHeight);
  useEffect(() => {
    // Re-measure existing rows when the height changes (throttled to one frame so
    // dragging stays smooth even with many rows loaded).
    const id = requestAnimationFrame(() => gridRef.current?.api?.resetRowHeights());
    return () => cancelAnimationFrame(id);
  }, [rowHeight]);

  function startRowResize(e: React.MouseEvent) {
    e.preventDefault();
    const startY = e.clientY;
    const startH = rowHeight;
    let latest = startH;
    const onMove = (ev: MouseEvent) => {
      latest = Math.max(MIN_ROW_HEIGHT, Math.min(MAX_ROW_HEIGHT, startH + (ev.clientY - startY)));
      setRowHeight(latest);
    };
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      document.body.classList.remove("row-resizing");
      localStorage.setItem(ROW_HEIGHT_KEY, String(latest)); // persist on release
    };
    document.body.classList.add("row-resizing"); // ns-resize cursor + no text select
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  }

  function resetRowHeight() {
    setRowHeight(DEFAULT_ROW_HEIGHT);
    localStorage.setItem(ROW_HEIGHT_KEY, String(DEFAULT_ROW_HEIGHT));
  }

  // Rows actually shown in the grid — optionally collapsed to one per merchant.
  const displayRows = useMemo(
    () => (uniqueMerchants && rows ? dedupeByMerchant(rows) : rows ?? []),
    [uniqueMerchants, rows],
  );

  // The shared merchant pattern across the current selection (for "save as rule").
  const rulePattern = useMemo(() => {
    if (!rows) return null;
    const sel = rows.filter((r) => selectedIds.includes(r.id));
    return commonMerchantPattern(sel.map((r) => (r.merchant ?? r.description_raw).toLowerCase()));
  }, [rows, selectedIds]);

  // name → id maps for committing inline dropdown edits.
  const catByName = useMemo(() => new Map(categories.map((c) => [c.name, c.id])), [categories]);
  const ccByName = useMemo(() => new Map(costCenters.map((c) => [c.name, c.id])), [costCenters]);

  // Server-side filters shared by the list and the flag-dock counts, so the
  // dock always reflects the account + date range you're looking at.
  const filters = useMemo(
    () => ({
      account_id: accountFilter === "all" ? undefined : accountFilter,
      cost_center_id: costCenterFilter ?? undefined,
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
    }),
    [accountFilter, costCenterFilter, dateFrom, dateTo],
  );

  const loadRows = useCallback(async () => {
    // Rows + counts are the critical grid payload. The dock is secondary, so it
    // gets its own request with its own catch — a dock error (e.g. an older
    // backend without /api/dock) must never blank the grid.
    const [list, fc] = await Promise.all([
      api.listTransactions({ flag: view, limit: 1000, ...filters }),
      api.flagCounts(filters),
    ]);
    setRows(list.rows);
    setCounts(fc);
    api.getDock().then(setDock).catch(() => setDock(null));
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
      api.getCentralAccount().catch(() => null), // absent until reconciliation is set up
    ])
      .then(([cats, ccs, accts, cen]) => {
        setCategories(cats);
        setCostCenters(ccs);
        setAccounts(accts);
        setCentral(cen);
      })
      .catch((e: Error) => setError(e.message));
  }, [active]);

  useEffect(() => {
    if (active) loadRows().catch((e: Error) => setError(e.message));
  }, [active, loadRows]);

  // The dock refreshes on a 60s client-side timer (§7.3) — overdue bills and
  // counts can change as time passes without a user action.
  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => {
      api.getDock().then(setDock).catch(() => {});
      api.flagCounts(filters).then(setCounts).catch(() => {});
    }, 60_000);
    return () => window.clearInterval(id);
  }, [active, filters]);

  async function snoozeDock(entryKey: string, days: number) {
    const until = new Date(Date.now() + days * 86_400_000).toISOString().slice(0, 10);
    try {
      setDock(await api.snoozeDock(entryKey, until));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  async function unsnoozeDock(entryKey: string) {
    try {
      setDock(await api.unsnoozeDock(entryKey));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  function pickEntity(costCenterId: number) {
    setCostCenterFilter(costCenterId);
    if (view === "green") setView("review");
    setDockOpen(false);
  }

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
      // Notes is a plain text field, not a categorization axis — a separate
      // endpoint that never re-runs the cascade or learns. Patch the row in place.
      if (field === "notes") {
        const next = (e.newValue ?? "") || null;
        if (next !== (e.oldValue ?? null)) {
          const updated = await api.updateNotes(e.data.id, next);
          setRows((rs) => (rs ? rs.map((r) => (r.id === updated.id ? updated : r)) : rs));
        }
        return;
      }

      let result: Awaited<ReturnType<typeof api.overrideTransaction>> | null = null;
      if (field === "category_name") {
        const id = catByName.get(e.newValue);
        if (id && id !== e.data.category_id) {
          result = await api.overrideTransaction(e.data.id, { category_id: id });
        }
      } else if (field === "cost_center_name") {
        const id = ccByName.get(e.newValue);
        if (id && id !== e.data.cost_center_id) {
          result = await api.overrideTransaction(e.data.id, { cost_center_id: id });
        }
      }
      if (result) {
        // Patch the edited row AND any rows the learning propagated to, in place
        // (no reload) — so the row you just edited stays put and you can go
        // straight to its cost-center cell, while other same-merchant rows still
        // update. Rows that change flag stay visible until the next refresh.
        const updated = [result.transaction, ...result.also_updated];
        const byId = new Map(updated.map((r) => [r.id, r]));
        setRows((rs) => (rs ? rs.map((r) => byId.get(r.id) ?? r) : rs));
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
      { headerName: "Merchant", field: "merchant", width: 170, tooltipField: "merchant" },
      {
        headerName: "Description",
        field: "description_raw",
        flex: 1,
        minWidth: 200,
        tooltipField: "description_raw",
      },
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
      {
        headerName: "Notes",
        field: "notes",
        width: 160,
        editable: true,
        cellEditor: "agLargeTextCellEditor",
        cellEditorPopup: true,
        cellEditorParams: { maxLength: 2000, rows: 5, cols: 44 },
        tooltipField: "notes",
        cellClass: "editable-cell",
      },
      {
        headerName: "",
        colId: "why",
        width: 52,
        sortable: false,
        filter: false,
        resizable: false,
        cellRenderer: WhyCell,
        cellClass: "why-cell",
      },
    ],
    [categories, costCenters],
  );

  const defaultColDef = useMemo<ColDef<Transaction>>(
    () => ({ sortable: true, resizable: true, filter: true, floatingFilter: true }),
    [],
  );

  async function applyBulk(
    patch: { category_id?: number; cost_center_id?: number },
    saveAsRule: boolean,
  ) {
    setError(null);
    setNotice(null);
    try {
      const ids = selectedIds;
      const sel = (rows ?? []).filter((r) => ids.includes(r.id));
      await api.bulkOverride(ids, patch);

      if (saveAsRule && rulePattern) {
        const accountIds = new Set(sel.map((r) => r.account_id));
        const rule = await api.createRule({
          kind: "one_off_rule",
          name: `Auto: contains "${rulePattern}"`,
          vendor_mode: "substring",
          vendor_pattern: rulePattern,
          category_id: patch.category_id ?? null,
          cost_center_id: patch.cost_center_id ?? null,
          account_ids: accountIds.size === 1 ? [[...accountIds][0]] : [],
        });
        // Apply it to matching rows you didn't select too (as the Why panel and the
        // Reconcile tab's "Make a rule" do), not just future imports. Only rows this
        // rule matches change; other rows' tags (AI included) are left alone.
        const res = await api.applyRule(rule.id);
        setNotice(
          `Saved rule "${rule.name}" — ${res.updated} more matching row${res.updated === 1 ? "" : "s"} ` +
            "updated, and future matches tag automatically.",
        );
      } else if (saveAsRule) {
        setNotice(
          "Applied. These rows don't share a common merchant, so no rule was saved — select rows from one merchant to auto-create one.",
        );
      }

      gridRef.current?.api.deselectAll();
      setSelectedIds([]);
      await loadRows();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  // Accept the current inferred tags on one axis for all selected rows (the bulk
  // "Confirm category" / "Confirm cost center"). Per-axis on purpose so, e.g.,
  // confirming the category of many Uber rides doesn't lock their cost centers.
  async function confirmBulk(axes: { category?: boolean; cost_center?: boolean }) {
    setError(null);
    setNotice(null);
    try {
      const res = await api.confirmBulk(selectedIds, axes);
      gridRef.current?.api.deselectAll();
      setSelectedIds([]);
      await loadRows();
      const which = axes.category ? "category" : "cost center";
      setNotice(`Confirmed the ${which} on ${res.updated} row(s).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  // Bulk "Ask AI": send the selected rows to Claude, but only the ones still
  // selected rows (force=true server-side, like the per-row "Ask AI"): it
  // re-classifies every non-manual axis, so yellow/inferred rows are included —
  // only rows you set manually are left untouched. Sent in chunks so we can show
  // a progress bar and allow cancel; each chunk is classified concurrently on the
  // server, so this is much faster than one-at-a-time.
  async function askAiBulk() {
    if (aiProgress) return; // already running
    const ids = [...selectedIds];
    const ok = await askConfirm({
      title: `Ask the AI to categorize ${ids.length} transaction(s)?`,
      message:
        "It sends each selected row (except ones you've set manually) for a category and " +
        "personal/business guess. This makes paid Anthropic API calls.",
      confirmLabel: "Ask AI",
    });
    if (!ok) return;
    cancelAiRef.current = false;
    setError(null);
    setNotice(null);
    setAiProgress({ done: 0, total: ids.length });
    const CHUNK = 12;
    let classified = 0;
    let skipped = 0;
    let errored = 0;
    try {
      for (let i = 0; i < ids.length; i += CHUNK) {
        if (cancelAiRef.current) break;
        const res = await api.classifyBulk(ids.slice(i, i + CHUNK));
        classified += res.classified;
        skipped += res.skipped;
        errored += res.errored;
        setAiProgress({ done: Math.min(i + CHUNK, ids.length), total: ids.length });
      }
      const stopped = cancelAiRef.current;
      gridRef.current?.api.deselectAll();
      setSelectedIds([]);
      await loadRows();
      setNotice(
        `AI ${stopped ? "stopped — " : ""}categorized ${classified} row(s); ${skipped} kept (manual); ${errored} failed.`,
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAiProgress(null);
    }
  }

  return (
    <div className="grid-workspace">
      <FlagDock
        counts={counts}
        view={view}
        onView={setView}
        dock={dock}
        open={dockOpen}
        onToggle={() => setDockOpen((o) => !o)}
        onSnooze={snoozeDock}
        onUnsnooze={unsnoozeDock}
        onPickEntity={pickEntity}
        activeEntityName={
          costCenterFilter == null ? null : costCenters.find((c) => c.id === costCenterFilter)?.name ?? null
        }
        onClearEntity={() => setCostCenterFilter(null)}
      />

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
        {central && (
          <button
            className={accountFilter === central.id ? "acct-tab active" : "acct-tab"}
            onClick={() => setAccountFilter(central.id)}
            title="The reimbursement bank account — assign its deposits to buildings here"
          >
            🏦 {central.display_name}
            {central.last4 ? ` ••${central.last4}` : ""}
          </button>
        )}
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
        <button
          className={uniqueMerchants ? "preset active" : "preset"}
          onClick={() => setUniqueMerchants((u) => !u)}
          title="Show one row per merchant. Handy for asking the AI once per merchant, then confirming the category to fill the duplicates."
        >
          Unique merchants
        </button>
        <span className="muted">
          {rows ? `${displayRows.length} shown${uniqueMerchants ? " (unique)" : ""}` : "…"}
          {counts ? ` · ${counts.total} total` : ""}
        </span>
        <button className="ghost" onClick={() => loadRows().catch(() => {})}>
          Refresh
        </button>
        <span
          className="row-resize-handle"
          role="separator"
          aria-label="Drag to resize rows"
          title="Drag up or down to resize the rows · double-click to reset"
          onMouseDown={startRowResize}
          onDoubleClick={resetRowHeight}
        >
          ↕ Rows
        </span>
      </div>

      {error && <div className="panel-error">{error}</div>}
      {notice && (
        <div className="rules-notice" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
      {aiProgress && (
        <div className="ai-progress">
          <div className="ai-progress-track">
            <div
              className="ai-progress-fill"
              style={{ width: `${(aiProgress.done / Math.max(1, aiProgress.total)) * 100}%` }}
            />
          </div>
          <span className="muted">
            Asking AI… {aiProgress.done}/{aiProgress.total}
          </span>
          <button className="ghost" onClick={() => (cancelAiRef.current = true)}>
            Cancel
          </button>
        </div>
      )}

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
            rowHeight={rowHeight}
            rowData={displayRows}
            columnDefs={columnDefs}
            defaultColDef={defaultColDef}
            getRowId={(p) => String(p.data.id)}
            context={gridContext}
            quickFilterText={search}
            singleClickEdit
            stopEditingWhenCellsLoseFocus
            tooltipShowDelay={600}
            rowSelection={{
              mode: "multiRow",
              checkboxes: true,
              headerCheckbox: true,
              // Excel-style range selection lives on the checkboxes: click one
              // checkbox, then shift-click another to select the whole range
              // (ctrl/⌘-click toggles individual rows). We deliberately DON'T
              // enable row-body click selection — with singleClickEdit, a plain
              // click on any cell would clear the checkbox multi-selection, which
              // breaks the "check several rows, then click a cell to edit" flow.
              enableClickSelection: false,
              // "Select all" picks only the rows passing the current search/filters,
              // so you can filter to one merchant, select all, and save a rule.
              selectAll: "filtered",
            }}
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
          onConfirm={confirmBulk}
          onAskAi={askAiBulk}
          aiBusy={aiProgress != null}
          rulePattern={rulePattern}
          onClear={() => {
            gridRef.current?.api.deselectAll();
            setSelectedIds([]);
          }}
        />
      )}

      {whyId != null && (
        <TransactionPanel
          txnId={whyId}
          categories={categories}
          costCenters={costCenters}
          onClose={() => setWhyId(null)}
          onSaved={() => loadRows().catch(() => {})}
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
  dock,
  open,
  onToggle,
  onSnooze,
  onUnsnooze,
  onPickEntity,
  activeEntityName,
  onClearEntity,
}: {
  counts: FlagCounts | null;
  view: FlagView;
  onView: (v: FlagView) => void;
  dock: DockData | null;
  open: boolean;
  onToggle: () => void;
  onSnooze: (entryKey: string, days: number) => void;
  onUnsnooze: (entryKey: string) => void;
  onPickEntity: (costCenterId: number) => void;
  activeEntityName: string | null;
  onClearEntity: () => void;
}) {
  const countFor = (k: "red" | "yellow" | "green") => (counts ? counts[k] : "–");
  const overdueActive = dock?.overdue_active ?? 0;
  const tallyAlerts = dock?.tally_alerts.length ?? 0;
  const hasDetail =
    (dock?.overdue.length ?? 0) > 0 || (dock?.entity_groups.length ?? 0) > 0 || tallyAlerts > 0;
  return (
    <div className="flag-dock-wrap">
      <div className="flag-dock">
        {/* One control for the one choice (UI overhaul 2026-10-08): which rows the
            grid shows. Review = red + yellow, the daily queue. */}
        <div className="seg" role="group" aria-label="Show">
          <button
            className={`seg-btn${view === "review" ? " active" : ""}`}
            title="Your daily queue: everything that's yellow or red."
            onClick={() => onView("review")}
          >
            Review <span className="seg-count">{counts ? counts.red + counts.yellow : "–"}</span>
          </button>
          {(["red", "yellow", "green"] as const).map((k) => (
            <button
              key={k}
              className={`seg-btn dock-count ${k}${view === k ? " active" : ""}`}
              title={FLAG_TIP[k]}
              onClick={() => onView(k)}
            >
              <span className={`flag-pill flag-${k}`} /> {k[0].toUpperCase() + k.slice(1)}{" "}
              <span className="seg-count">{countFor(k)}</span>
            </button>
          ))}
          <button
            className={`seg-btn${view === "all" ? " active" : ""}`}
            title="Every transaction, regardless of flag."
            onClick={() => onView("all")}
          >
            All <span className="seg-count">{counts ? counts.red + counts.yellow + counts.green : "–"}</span>
          </button>
        </div>
        <button
          className={`dock-toggle${overdueActive > 0 || tallyAlerts > 0 ? " has-overdue" : ""}`}
          onClick={onToggle}
          title="Overdue recurring bills, per-entity flag groups, and building tally alerts"
          disabled={!hasDetail}
        >
          {overdueActive > 0
            ? `⚠️ ${overdueActive} overdue`
            : tallyAlerts > 0
              ? `⚠️ ${tallyAlerts} over range`
              : "Details"}{" "}
          {hasDetail ? (open ? "▴" : "▾") : ""}
        </button>
        {activeEntityName && (
          <button className="dock-entity-chip" onClick={onClearEntity} title="Clear entity filter">
            {activeEntityName} ✕
          </button>
        )}
      </div>

      {open && hasDetail && dock && (
        <div className="flag-dock-panel">
          {dock.overdue.length > 0 && (
            <div className="dock-section">
              <h4>Overdue recurring bills</h4>
              {dock.overdue.map((o) => (
                <div key={o.entry_key} className={`dock-overdue${o.is_snoozed ? " snoozed" : ""}`}>
                  <span className="dock-overdue-name">⚠️ {o.name}</span>
                  <span className="muted">
                    expected ~{o.expected_date}, last seen {o.last_seen}
                  </span>
                  {o.is_snoozed ? (
                    <span className="dock-snooze-actions">
                      <span className="muted">snoozed until {o.snoozed_until}</span>
                      <button className="ghost" onClick={() => onUnsnooze(o.entry_key)}>
                        Unsnooze
                      </button>
                    </span>
                  ) : (
                    <span className="dock-snooze-actions">
                      <button className="ghost" onClick={() => onSnooze(o.entry_key, 7)}>
                        Snooze 1wk
                      </button>
                      <button className="ghost" onClick={() => onSnooze(o.entry_key, 30)}>
                        1mo
                      </button>
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}
          {dock.entity_groups.length > 0 && (
            <div className="dock-section">
              <h4>Needs attention by entity</h4>
              <div className="dock-entity-grid">
                {dock.entity_groups.map((g) => (
                  <button
                    key={g.cost_center_id}
                    className="dock-entity"
                    onClick={() => onPickEntity(g.cost_center_id)}
                    title={`Filter the grid to ${g.name}`}
                  >
                    <span className="dock-entity-name">{g.name}</span>
                    {g.red > 0 && <span className="dock-mini red">{g.red} red</span>}
                    {g.yellow > 0 && <span className="dock-mini yellow">{g.yellow} yellow</span>}
                  </button>
                ))}
              </div>
            </div>
          )}
          {dock.tally_alerts.length > 0 && (
            <div className="dock-section">
              <h4>Building balances out of range</h4>
              <div className="dock-entity-grid">
                {dock.tally_alerts.map((a) => (
                  <button
                    key={a.cost_center_id}
                    className="dock-entity"
                    onClick={() => onPickEntity(a.cost_center_id)}
                    title={`Filter the grid to ${a.name}`}
                  >
                    <span className="dock-entity-name">⚠️ {a.name}</span>
                    <span className="dock-mini red">
                      {balanceWords(-a.tally_cents, { short: true })}
                    </span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ─── Bulk-apply toolbar ─────────────────────────────────────────────────────────

function BulkToolbar({
  count,
  categories,
  costCenters,
  onApply,
  onConfirm,
  onAskAi,
  aiBusy,
  rulePattern,
  onClear,
}: {
  count: number;
  categories: Category[];
  costCenters: CostCenter[];
  onApply: (patch: { category_id?: number; cost_center_id?: number }, saveAsRule: boolean) => void;
  onConfirm: (axes: { category?: boolean; cost_center?: boolean }) => void;
  onAskAi: () => void;
  aiBusy: boolean;
  rulePattern: string | null;
  onClear: () => void;
}) {
  const [catId, setCatId] = useState("");
  const [ccId, setCcId] = useState("");
  const [saveRule, setSaveRule] = useState(false);
  const canApply = catId !== "" || ccId !== "";

  function apply() {
    const patch: { category_id?: number; cost_center_id?: number } = {};
    if (catId) patch.category_id = Number(catId);
    if (ccId) patch.cost_center_id = Number(ccId);
    if (catId || ccId) onApply(patch, saveRule);
    setCatId("");
    setCcId("");
    setSaveRule(false);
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
      <label className="bulk-saverule">
        <input
          type="checkbox"
          checked={saveRule}
          onChange={(e) => setSaveRule(e.target.checked)}
        />
        <span className="bulk-saverule-text">
          Also save as a rule{rulePattern ? ` (“${rulePattern}”)` : ""}
        </span>
        <span className="bulk-saverule-pop">
          {rulePattern ? (
            <>
              New rule: vendor contains “<strong>{rulePattern}</strong>”
            </>
          ) : (
            "These rows don't share a common merchant, so no rule can be auto-created. Select rows from one merchant to use this."
          )}
        </span>
      </label>
      <button disabled={!canApply} onClick={apply}>
        Apply to {count}
      </button>
      <span className="bulk-confirm-group">
        <span className="bulk-confirm-label" title="Accept the current (inferred) tags as correct — turns them green — without re-picking. The two axes are kept separate.">
          Confirm current:
        </span>
        <button className="ghost" onClick={() => onConfirm({ category: true })}>
          ✓ Category
        </button>
        <button className="ghost" onClick={() => onConfirm({ cost_center: true })}>
          ✓ Cost center
        </button>
      </span>
      <button
        className="ghost"
        onClick={onAskAi}
        disabled={aiBusy}
        title="Send the selected rows to the AI for a category + personal/business guess. Re-classifies even already-tagged rows; only your manual edits are left untouched."
      >
        {aiBusy ? "🤖 Asking…" : "🤖 Ask AI"}
      </button>
      <button className="ghost" onClick={onClear}>
        Clear
      </button>
    </div>
  );
}
