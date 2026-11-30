// Reconciliation (Phase 2) — the central reimbursement account.
//
// Chunk A: set up the one central (bank) account, then import its statement.
// Deposits are auto-attributed to buildings (matched by description) and tagged
// as reimbursements, so each building's running tally in Dashboards moves toward
// settled. Formal reconciliation runs + a report view arrive in the next chunk.

import { Fragment, useEffect, useMemo, useState } from "react";
import {
  api,
  formatCents,
  type Account,
  type CostCenter,
  type DepositMapEntry,
  type ReconCoverageCheck,
  type ReconDrillTxn,
  type ReconEntityResult,
  type ReconRunDetail,
  type ReconRunSummary,
  type ReconSplitInfo,
  type ReconWriteoff,
  type UnmatchedDeposit,
} from "../api";
import { CentralTagEditor } from "./CentralTagEditor";
import { BalanceText } from "./common/Balance";
import { ConfirmDialog, Dialog, SidePanel } from "./common/Dialog";
import { askConfirm } from "./common/confirm";
import { SortHeader, cycleSort, type SortState } from "./common/TableSort";

export function ReconcilePanel({ onImportStatement }: { onImportStatement?: () => void } = {}) {
  const [central, setCentral] = useState<Account | null | undefined>(undefined); // undefined = loading
  const [error, setError] = useState<string | null>(null);
  // Bumped after an import or a deposit assignment so the attribution queue and
  // the learned-rules list both refresh.
  const [reloadKey, setReloadKey] = useState(0);
  const bump = () => setReloadKey((k) => k + 1);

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
    return (
      <div className="panel">
        <h2>Reconciliation</h2>
        <p className="panel-help">
          Reconciliation compares your imported credit-card charges against the reimbursements
          deposited into your central bank account. Set that account up first in the{" "}
          <strong>Accounts</strong> tab (under "Reimbursement account"), then come back here.
        </p>
      </div>
    );
  }

  return (
    <div className="reconcile-tab">
      <div className="panel recon-intro">
        <div>
          <h2>Reconciliation</h2>
          <p className="panel-help">
            Deposits into <strong>{central.display_name}</strong> are matched to a building by their
            description. Review what couldn't be matched, then run a reconciliation per period.
          </p>
        </div>
        {onImportStatement && (
          <button className="ghost" onClick={onImportStatement}>
            🏦 Import a bank statement →
          </button>
        )}
      </div>
      <AttributeDeposits centralId={central.id} reloadKey={reloadKey} onChanged={bump} />
      <MoneyOutToReview centralId={central.id} reloadKey={reloadKey} onChanged={bump} />
      <ReconciliationRuns />
      <DepositSplits reloadKey={reloadKey} onChanged={bump} />
      <DepositAttributionRules reloadKey={reloadKey} />
    </div>
  );
}

// ─── Attribute deposits to buildings (Chunk C) ──────────────────────────────────
//
// The reimbursement statement's deposits that we couldn't match to a building
// land on Needs-Review. Rather than send the operator hunting in the workspace
// grid, surface them right here with an inline "assign to building" — which runs
// the normal transaction override, so it also teaches the payer→building map and
// back-fills siblings.

// ─── Shared by both review queues: search + sort + count (UI overhaul 2026-10-08)
//
// The queues can run to hundreds of rows on a real statement, so each sits in
// its own scroll box with a search (description, date or amount) and sortable
// columns. The row whose editor is open always stays listed, even if the search
// would hide it, so typing doesn't make your work disappear.

type QueueSortKey = "date" | "description" | "amount";

function useQueue(rows: UnmatchedDeposit[] | null, openId: number | null) {
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortState<QueueSortKey>>(null);
  const shown = useMemo(() => {
    if (!rows) return [];
    const q = search.trim().toLowerCase();
    const hit = (r: UnmatchedDeposit) =>
      r.id === openId ||
      !q ||
      `${r.posted_date} ${r.merchant ?? ""} ${r.description_raw} ${formatCents(r.amount_cents)}`
        .toLowerCase()
        .includes(q);
    const out = rows.filter(hit);
    if (sort) {
      const dir = sort.dir === "asc" ? 1 : -1;
      out.sort((a, b) => {
        if (sort.key === "amount") return dir * (Math.abs(a.amount_cents) - Math.abs(b.amount_cents));
        if (sort.key === "description")
          return dir * (a.merchant ?? a.description_raw).localeCompare(b.merchant ?? b.description_raw);
        return dir * a.posted_date.localeCompare(b.posted_date);
      });
    }
    return out;
  }, [rows, search, sort, openId]);
  const onSort = (k: QueueSortKey) => setSort((s) => cycleSort(s, k, k === "description" ? "asc" : "desc"));
  return { search, setSearch, sort, onSort, shown };
}

function QueueToolbar({
  search,
  onSearch,
  shown,
  total,
  placeholder,
}: {
  search: string;
  onSearch: (s: string) => void;
  shown: number;
  total: number;
  placeholder: string;
}) {
  return (
    <div className="list-toolbar">
      <input
        type="search"
        className="list-search"
        placeholder={placeholder}
        value={search}
        onChange={(e) => onSearch(e.target.value)}
      />
      <span className="muted queue-count">
        {shown === total ? `${total} to review` : `Showing ${shown} of ${total}`}
      </span>
    </div>
  );
}

function AttributeDeposits({
  centralId,
  reloadKey,
  onChanged,
}: {
  centralId: number;
  reloadKey: number;
  onChanged: () => void;
}) {
  const [deposits, setDeposits] = useState<UnmatchedDeposit[] | null>(null);
  const [buildings, setBuildings] = useState<CostCenter[]>([]);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The deposit open for splitting across buildings, or for tagging as
  // "not a reimbursement" (null = none). Opens as a row under that deposit.
  const [open, setOpen] = useState<{ id: number; mode: "split" | "tag" } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const toggle = (id: number, mode: "split" | "tag") =>
    setOpen(open?.id === id && open.mode === mode ? null : { id, mode });

  function load() {
    api.listUnmatchedDeposits().then(setDeposits).catch((e: Error) => setError(e.message));
  }
  useEffect(load, [reloadKey]);
  useEffect(() => {
    api
      .listCostCenters({ only_active: true })
      .then((ccs) => setBuildings(ccs.filter((c) => c.kind === "business" && !c.is_sentinel)))
      .catch(() => setBuildings([]));
  }, []);

  async function assign(id: number, costCenterId: number) {
    setBusy(id);
    setError(null);
    try {
      await api.overrideTransaction(id, { cost_center_id: costCenterId });
      onChanged(); // reloads this queue (assigned + siblings drop off) and the rules list
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  const queue = useQueue(deposits, open?.id ?? null);
  if (deposits === null) return null;

  return (
    <div className="panel">
      <h2>
        Deposits to attribute{" "}
        {deposits.length > 0 && <span className="count-badge">{deposits.length}</span>}
      </h2>
      <p className="panel-help">
        Deposits we couldn't match to a building. Assign each reimbursement to the building it
        reimburses — we'll remember the payer, so future deposits from them attribute automatically
        and any siblings on this list update too. Anything that isn't a reimbursement (a transfer
        from checking, interest, a brokerage move) → <strong>Not a reimbursement…</strong>
      </p>
      {error && <div className="panel-error">{error}</div>}
      {notice && (
        <div className="result-toast" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
      {deposits.length === 0 ? (
        <p className="muted">Nothing to attribute — every deposit is accounted for. 🎉</p>
      ) : (
        <>
          <QueueToolbar
            search={queue.search}
            onSearch={queue.setSearch}
            shown={queue.shown.length}
            total={deposits.length}
            placeholder="Search deposits…"
          />
          <div className="list-scroll queue-scroll">
            <table className="ctable">
              <thead>
                <tr>
                  <SortHeader label="Date" sortKey="date" sort={queue.sort} onSort={queue.onSort} />
                  <SortHeader label="Description" sortKey="description" sort={queue.sort} onSort={queue.onSort} />
                  <SortHeader label="Amount" sortKey="amount" sort={queue.sort} onSort={queue.onSort} className="num" />
                  <th>Assign to building</th>
                </tr>
              </thead>
              <tbody>
                {queue.shown.map((d) => (
                  <Fragment key={d.id}>
                    <tr className={open?.id === d.id ? "splitting-row" : undefined}>
                      <td>{d.posted_date}</td>
                      <td>{d.merchant ?? d.description_raw}</td>
                      <td className="num pos">{formatCents(d.amount_cents)}</td>
                      <td className="attribute-actions">
                        <select
                          defaultValue=""
                          disabled={busy === d.id}
                          onChange={(e) => e.target.value && assign(d.id, Number(e.target.value))}
                        >
                          <option value="">{busy === d.id ? "Assigning…" : "Choose a building…"}</option>
                          {buildings.map((b) => (
                            <option key={b.id} value={b.id}>
                              {b.name}
                            </option>
                          ))}
                        </select>
                        <button className="ghost" disabled={busy === d.id} onClick={() => toggle(d.id, "split")}>
                          {open?.id === d.id && open.mode === "split" ? "Close" : "Split…"}
                        </button>
                        <button className="ghost" disabled={busy === d.id} onClick={() => toggle(d.id, "tag")}>
                          {open?.id === d.id && open.mode === "tag" ? "Close" : "Not a reimbursement…"}
                        </button>
                      </td>
                    </tr>
                    {/* Editors open right under their deposit (not below the whole
                        list), so it's obvious which deposit is being worked on. */}
                    {open?.id === d.id && (
                      <tr className="split-editor-row">
                        <td colSpan={4}>
                          {open.mode === "split" ? (
                            <SplitEditor
                              deposit={d}
                              buildings={buildings}
                              onCancel={() => setOpen(null)}
                              onDone={() => {
                                setOpen(null);
                                onChanged();
                              }}
                            />
                          ) : (
                            <CentralTagEditor
                              row={d}
                              centralId={centralId}
                              direction="in"
                              onCancel={() => setOpen(null)}
                              onDone={(msg) => {
                                setOpen(null);
                                setNotice(msg);
                                onChanged();
                              }}
                            />
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Money out to review (decision 2026-10-07) ──────────────────────────────────
//
// The reimbursement statement is the account's full activity, so money also goes
// OUT of it: credit-card payments, transfers to checking / brokerage, the odd
// personal or building payment. Untagged ones are listed here; "Tag…" opens the
// same editor as "Not a reimbursement…", with an optional rule so next month's
// statement tags them automatically.

function MoneyOutToReview({
  centralId,
  reloadKey,
  onChanged,
}: {
  centralId: number;
  reloadKey: number;
  onChanged: () => void;
}) {
  const [rows, setRows] = useState<UnmatchedDeposit[] | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.listUnreviewedOutgoing().then(setRows).catch((e: Error) => setError(e.message));
  }, [reloadKey]);

  const queue = useQueue(rows, openId);
  if (rows === null) return null;

  return (
    <div className="panel">
      <h2>
        Money out to review{" "}
        {rows.length > 0 && <span className="count-badge">{rows.length}</span>}
      </h2>
      <p className="panel-help">
        Payments out of the reimbursement account that aren't tagged yet. Most are credit-card
        payments or transfers between the family's own accounts: tag them <strong>Transfer</strong>{" "}
        (left out of totals) so the card charges they pay aren't counted twice. Tick{" "}
        <strong>Make a rule</strong> to handle every similar row, now and on future statements.
      </p>
      {error && <div className="panel-error">{error}</div>}
      {notice && (
        <div className="result-toast" onClick={() => setNotice(null)}>
          {notice}
        </div>
      )}
      {rows.length === 0 ? (
        <p className="muted">Nothing to review — every payment out is tagged. 🎉</p>
      ) : (
        <>
          <QueueToolbar
            search={queue.search}
            onSearch={queue.setSearch}
            shown={queue.shown.length}
            total={rows.length}
            placeholder="Search payments out…"
          />
          <div className="list-scroll queue-scroll">
            <table className="ctable">
              <thead>
                <tr>
                  <SortHeader label="Date" sortKey="date" sort={queue.sort} onSort={queue.onSort} />
                  <SortHeader label="Description" sortKey="description" sort={queue.sort} onSort={queue.onSort} />
                  <SortHeader label="Amount" sortKey="amount" sort={queue.sort} onSort={queue.onSort} className="num" />
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {queue.shown.map((r) => (
                  <Fragment key={r.id}>
                    <tr className={openId === r.id ? "splitting-row" : undefined}>
                      <td>{r.posted_date}</td>
                      <td>{r.merchant ?? r.description_raw}</td>
                      <td className="num neg">{formatCents(r.amount_cents)}</td>
                      <td className="attribute-actions">
                        <button className="ghost" onClick={() => setOpenId(openId === r.id ? null : r.id)}>
                          {openId === r.id ? "Close" : "Tag…"}
                        </button>
                      </td>
                    </tr>
                    {openId === r.id && (
                      <tr className="split-editor-row">
                        <td colSpan={4}>
                          <CentralTagEditor
                            row={r}
                            centralId={centralId}
                            direction="out"
                            onCancel={() => setOpenId(null)}
                            onDone={(msg) => {
                              setOpenId(null);
                              setNotice(msg);
                              onChanged();
                            }}
                          />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Split one lump-sum deposit across buildings (Chunk C / 2.6) ─────────────────

function SplitEditor({
  deposit,
  buildings,
  onCancel,
  onDone,
}: {
  deposit: UnmatchedDeposit;
  buildings: CostCenter[];
  onCancel: () => void;
  onDone: () => void;
}) {
  const [rows, setRows] = useState<{ ccId: number | ""; amount: string }[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .depositSplitSuggestion(deposit.id)
      .then((sug) => {
        const seeded = sug.allocations.map((a) => ({
          ccId: a.cost_center_id as number | "",
          amount: (a.suggested_cents / 100).toFixed(2),
        }));
        setRows(seeded.length ? seeded : [{ ccId: "", amount: "" }]);
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, [deposit.id]);

  const allocatedCents = rows.reduce(
    (sum, r) => sum + Math.round((parseFloat(r.amount) || 0) * 100),
    0,
  );
  const remaining = deposit.amount_cents - allocatedCents;

  function setRow(i: number, patch: Partial<{ ccId: number | ""; amount: string }>) {
    setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  }

  const noDupes = new Set(rows.map((r) => r.ccId)).size === rows.length;
  const valid =
    remaining === 0 &&
    rows.length > 0 &&
    rows.every((r) => r.ccId !== "" && (parseFloat(r.amount) || 0) > 0) &&
    noDupes;

  async function apply() {
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      await api.createDepositSplit(
        deposit.id,
        rows.map((r) => ({
          cost_center_id: Number(r.ccId),
          amount_cents: Math.round((parseFloat(r.amount) || 0) * 100),
        })),
      );
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="split-editor">
      <h3>Split {formatCents(deposit.amount_cents)} across buildings</h3>
      <p className="panel-help">
        {deposit.merchant ?? deposit.description_raw}. Divide this deposit among the buildings it
        reimburses — the amounts must add up to the full deposit. We've suggested covering the
        oldest outstanding balances first; adjust as needed. Each building's portion then settles its
        running balance (across months).
      </p>
      {error && <div className="panel-error">{error}</div>}
      {loading ? (
        <p className="muted">Loading suggestion…</p>
      ) : (
        <>
          <table className="ctable">
            <thead>
              <tr>
                <th>Building</th>
                <th className="num">Amount</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={i}>
                  <td>
                    <select
                      value={r.ccId}
                      onChange={(e) => setRow(i, { ccId: e.target.value ? Number(e.target.value) : "" })}
                    >
                      <option value="">Choose a building…</option>
                      {buildings.map((b) => (
                        <option key={b.id} value={b.id}>
                          {b.name}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="num">
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={r.amount}
                      onChange={(e) => setRow(i, { amount: e.target.value })}
                    />
                  </td>
                  <td className="actions">
                    <button
                      className="ghost"
                      disabled={rows.length === 1}
                      onClick={() => setRows((rs) => rs.filter((_, j) => j !== i))}
                    >
                      Remove
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="split-summary">
            <button className="ghost" onClick={() => setRows((rs) => [...rs, { ccId: "", amount: "" }])}>
              + Add building
            </button>
            <span className={`split-remaining${remaining === 0 ? " ok" : ""}`}>
              {remaining === 0
                ? "Fully allocated ✓"
                : remaining > 0
                  ? `${formatCents(remaining)} left to allocate`
                  : `${formatCents(-remaining)} over the deposit`}
            </span>
          </div>
          {!noDupes && <div className="panel-error">A building is listed more than once.</div>}
          <div className="mapping-actions">
            <button className="ghost" onClick={onCancel} disabled={busy}>
              Cancel
            </button>
            <button onClick={apply} disabled={!valid || busy}>
              {busy ? "Splitting…" : "Split deposit"}
            </button>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Split deposits list + undo (Chunk C / 2.6) ─────────────────────────────────

function DepositSplits({ reloadKey, onChanged }: { reloadKey: number; onChanged: () => void }) {
  const [splits, setSplits] = useState<ReconSplitInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    api.listDepositSplits().then(setSplits).catch((e: Error) => setError(e.message));
  }
  useEffect(load, [reloadKey]);

  async function undo(id: number) {
    const ok = await askConfirm({
      title: "Undo this split?",
      message: "The per-building portions are removed and the original deposit returns to the attribution queue.",
      confirmLabel: "Undo split",
    });
    if (!ok) return;
    setError(null);
    try {
      await api.deleteDepositSplit(id);
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (splits === null || splits.length === 0) return null; // nothing split yet → hide

  return (
    <div className="panel">
      <h2>Split deposits</h2>
      <p className="panel-help">
        Lump-sum deposits you've divided across buildings. Each building's portion counts as its own
        reimbursement (and settles that building's running balance). Undo to recombine and send the
        deposit back to the queue.
      </p>
      {error && <div className="panel-error">{error}</div>}
      <table className="ctable">
        <thead>
          <tr>
            <th>Date</th>
            <th>Deposit</th>
            <th className="num">Amount</th>
            <th>Allocated to</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          {splits.map((sp) => (
            <tr key={sp.id}>
              <td>{sp.posted_date}</td>
              <td>{sp.merchant ?? sp.description_raw}</td>
              <td className="num pos">{formatCents(sp.amount_cents)}</td>
              <td>
                {sp.allocations.map((a) => `${a.name} ${formatCents(a.amount_cents)}`).join(", ")}
              </td>
              <td className="actions">
                <button className="ghost" onClick={() => undo(sp.id)}>
                  Undo
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ─── Learned deposit → building rules (Chunk C) ─────────────────────────────────

type DepSortKey = "payer" | "building" | "matched";

function sortDepEntries(
  entries: DepositMapEntry[],
  sort: SortState<DepSortKey>,
): DepositMapEntry[] {
  if (!sort) return entries;
  const dir = sort.dir === "asc" ? 1 : -1;
  const cmp: Record<DepSortKey, (a: DepositMapEntry, b: DepositMapEntry) => number> = {
    payer: (a, b) => a.payer_key.localeCompare(b.payer_key),
    building: (a, b) => a.cost_center_name.localeCompare(b.cost_center_name),
    matched: (a, b) => a.match_count - b.match_count,
  };
  return entries.slice().sort((a, b) => dir * cmp[sort.key](a, b));
}

function DepositAttributionRules({ reloadKey }: { reloadKey: number }) {
  const [entries, setEntries] = useState<DepositMapEntry[] | null>(null);
  const [buildings, setBuildings] = useState<CostCenter[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [sort, setSort] = useState<SortState<DepSortKey>>(null);
  const [search, setSearch] = useState("");

  function toggleSort(key: DepSortKey) {
    setSort((cur) => cycleSort(cur, key, key === "matched" ? "desc" : "asc"));
  }

  function load() {
    api.listDepositMap().then(setEntries).catch((e: Error) => setError(e.message));
  }
  useEffect(load, [reloadKey]);
  useEffect(() => {
    api
      .listCostCenters({ only_active: true })
      .then((ccs) => setBuildings(ccs.filter((c) => c.kind === "business" && !c.is_sentinel)))
      .catch(() => setBuildings([]));
  }, []);

  async function repoint(id: number, ccId: number) {
    setError(null);
    try {
      await api.patchDepositMap(id, ccId);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function forget(id: number) {
    const ok = await askConfirm({
      title: "Forget this deposit rule?",
      message: "Deposits it attributed go back to Needs-Review for you to reassign.",
      confirmLabel: "Forget rule",
      danger: true,
    });
    if (!ok) return;
    setError(null);
    try {
      await api.deleteDepositMap(id);
      load();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (entries === null) return null;

  const q = search.trim().toLowerCase();
  const filtersActive = sort !== null || q !== "";
  const shown = sortDepEntries(
    entries.filter(
      (e) =>
        !q ||
        e.payer_key.toLowerCase().includes(q) ||
        e.cost_center_name.toLowerCase().includes(q),
    ),
    sort,
  );

  return (
    <div className="panel">
      <h2>Learned deposit attributions</h2>
      <p className="panel-help">
        When you assign a reimbursement deposit to a building in the workspace, we remember the payer
        so future deposits from them attribute automatically — even when the statement shows the
        management company's name instead of the building's. Uncertain deposits still wait on{" "}
        <strong>Needs-Review</strong>. Search or click a column to sort; re-point or forget a rule here.
      </p>
      {error && <div className="panel-error">{error}</div>}
      {entries.length === 0 ? (
        <p className="muted">
          No learned deposit rules yet. Assign an unmatched deposit to a building in the workspace and
          it'll show up here.
        </p>
      ) : (
        <>
          <div className="list-toolbar">
            <input
              type="search"
              className="list-search"
              placeholder="Search payer or building…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {filtersActive && (
              <button
                className="ghost list-reset"
                onClick={() => {
                  setSort(null);
                  setSearch("");
                }}
              >
                Clear
              </button>
            )}
          </div>
          <div className="list-scroll">
            <table className="ctable">
              <thead>
                <tr>
                  <SortHeader
                    label="Deposit payer (matched text)"
                    sortKey="payer"
                    sort={sort}
                    onSort={toggleSort}
                  />
                  <SortHeader label="Building" sortKey="building" sort={sort} onSort={toggleSort} />
                  <SortHeader
                    label="Matched"
                    sortKey="matched"
                    sort={sort}
                    onSort={toggleSort}
                    className="num"
                  />
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {shown.map((e) => (
                  <tr key={e.id}>
                    <td>{e.payer_key}</td>
                    <td>
                      <select
                        value={e.cost_center_id}
                        onChange={(ev) => repoint(e.id, Number(ev.target.value))}
                      >
                        {buildings.map((b) => (
                          <option key={b.id} value={b.id}>
                            {b.name}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="num">{e.match_count}</td>
                    <td className="actions">
                      <button className="ghost" onClick={() => forget(e.id)}>
                        Forget
                      </button>
                    </td>
                  </tr>
                ))}
                {shown.length === 0 && (
                  <tr>
                    <td colSpan={4} className="muted">
                      No rules match your search.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}

// ─── Reconciliation runs + report (chunk B; redesigned 2026-10-08) ────────────────
//
// Master–detail: on the left, "New run" (month presets, coverage gate) above the
// list of saved runs; on the right, the selected run as summary tiles + a
// per-building table. A building's transactions open in a side panel; a
// write-off is an in-app dialog (amount + reason). Balances are shown in words
// (common/Balance.tsx): a run's closing balance is positive when still owed.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

/** [first day, last day] of a month as ISO dates (local calendar, no UTC drift). */
function monthRange(year: number, month0: number): [string, string] {
  const last = new Date(year, month0 + 1, 0).getDate();
  return [`${year}-${pad2(month0 + 1)}-01`, `${year}-${pad2(month0 + 1)}-${pad2(last)}`];
}

/** "Apr 2026" for a whole calendar month, else "2026-04-03 → 2026-05-02". */
function windowLabel(start: string, end: string): string {
  const [y, m] = start.split("-").map(Number);
  const [full0, full1] = monthRange(y, m - 1);
  return start === full0 && end === full1 ? `${MONTHS[m - 1]} ${y}` : `${start} → ${end}`;
}

/** The month after the latest run, or last month when there are no runs yet. */
function nextUnreconciled(runs: ReconRunSummary[]): [string, string] {
  const now = new Date();
  if (runs.length === 0) return monthRange(now.getFullYear(), now.getMonth() - 1);
  const latest = runs.reduce((a, r) => (r.window_end > a ? r.window_end : a), runs[0].window_end);
  const [y, m, d] = latest.split("-").map(Number);
  const next = new Date(y, m - 1, d + 1);
  return monthRange(next.getFullYear(), next.getMonth());
}

type Preset = "next" | "last" | "this" | "custom";

function ReconciliationRuns() {
  const [runs, setRuns] = useState<ReconRunSummary[] | null>(null);
  const [preset, setPreset] = useState<Preset>("next");
  const [custom, setCustom] = useState<[string, string]>(() => {
    const n = new Date();
    return monthRange(n.getFullYear(), n.getMonth() - 1);
  });
  const [detail, setDetail] = useState<ReconRunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Non-null → the pre-run check stopped the run (missing statements, or a window
  // that skips or overlaps saved runs); show what's wrong + "Run anyway".
  // `win` is the window that was checked, so "Run anyway" runs exactly that window.
  const [gate, setGate] = useState<(ReconCoverageCheck & { win: [string, string] }) | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<ReconRunSummary | null>(null);

  async function loadRuns(selectFirst = false) {
    try {
      const rs = await api.listReconRuns();
      setRuns(rs);
      if (selectFirst && rs.length > 0) setDetail(await api.getReconRun(rs[0].id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }
  useEffect(() => {
    loadRuns(true);
  }, []);

  const now = new Date();
  const windows: Record<Preset, [string, string]> = {
    next: nextUnreconciled(runs ?? []),
    last: monthRange(now.getFullYear(), now.getMonth() - 1),
    this: monthRange(now.getFullYear(), now.getMonth()),
    custom,
  };
  const [start, end] = windows[preset];

  async function run(ignoreCoverage = false, win: [string, string] = [start, end]) {
    setBusy(true);
    setError(null);
    try {
      // Check statement coverage and run continuity first (unless the operator said run anyway).
      if (!ignoreCoverage) {
        const check = await api.reconCoverageCheck({ window_start: win[0], window_end: win[1] });
        if (check.gaps.length + check.skipped_periods.length + check.overlapping_runs.length > 0) {
          setGate({ ...check, win });
          return;
        }
      }
      const d = await api.createReconRun({
        window_start: win[0],
        window_end: win[1],
        ignore_coverage: ignoreCoverage,
        ignore_period_check: ignoreCoverage,
      });
      setGate(null);
      setDetail(d); // re-running the same window updates it in place (no duplicate run)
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

  async function remove(r: ReconRunSummary) {
    setBusy(true);
    setError(null);
    try {
      await api.deleteReconRun(r.id);
      setConfirmDelete(null);
      if (detail?.id === r.id) setDetail(null);
      loadRuns();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const presets: { key: Preset; label: string }[] = [
    { key: "next", label: "Next unreconciled" },
    { key: "last", label: "Last month" },
    { key: "this", label: "This month" },
    { key: "custom", label: "Custom" },
  ];

  return (
    <div className="panel recon-runs-panel">
      <div>
        <h2>Reconciliation runs</h2>
        <p className="panel-help">
          Reconcile one period at a time: each building's charges against its reimbursements. Any
          balance <strong>rolls forward</strong> into the next run; <strong>write it off</strong> if
          it won't be collected.
        </p>
      </div>
      {error && <div className="panel-error">{error}</div>}

      <div className="recon-layout">
        <div className="recon-side">
          <div className="recon-newrun recon-runform">
            <div className="recon-side-title">New run</div>
            <div className="dash-windows">
              {presets.map((p) => (
                <button
                  key={p.key}
                  className={`preset${preset === p.key ? " active" : ""}`}
                  disabled={busy}
                  onClick={() => {
                    setPreset(p.key);
                    setGate(null);
                  }}
                >
                  {p.label}
                </button>
              ))}
            </div>
            {preset === "custom" ? (
              <div className="recon-custom">
                <label>
                  <span>From</span>
                  <input
                    type="date"
                    className="field"
                    value={custom[0]}
                    disabled={busy}
                    onChange={(e) => {
                      setCustom([e.target.value, custom[1]]);
                      setGate(null);
                    }}
                  />
                </label>
                <label>
                  <span>To</span>
                  <input
                    type="date"
                    className="field"
                    value={custom[1]}
                    disabled={busy}
                    onChange={(e) => {
                      setCustom([custom[0], e.target.value]);
                      setGate(null);
                    }}
                  />
                </label>
              </div>
            ) : (
              <div className="recon-window-label">{windowLabel(start, end)}</div>
            )}
            <button
              className="btn-primary"
              onClick={() => run(false)}
              disabled={busy || !start || !end || end < start}
            >
              {busy ? "Running…" : "Run reconciliation"}
            </button>

            {gate && (
              <div className="recon-coverage-gate">
                {gate.gaps.length > 0 && (
                  <>
                    <strong>Some statements don't cover this window.</strong>
                    <ul className="recon-gap-list">
                      {gate.gaps.map((g) => (
                        <li key={g.account_id}>
                          <strong>{g.account_display_name}</strong>: missing{" "}
                          {g.missing.map(([a, b], i) => (
                            <span key={i}>
                              {i > 0 ? "; " : ""}
                              {a} → {b}
                            </span>
                          ))}
                        </li>
                      ))}
                    </ul>
                  </>
                )}
                {gate.skipped_periods.length + gate.overlapping_runs.length > 0 && (
                  <>
                    <strong>This window doesn't line up with your saved runs.</strong>
                    <ul className="recon-gap-list">
                      {gate.skipped_periods.map(([a, b]) => (
                        <li key={`skip-${a}`}>
                          <strong>Skipped</strong>: no run covers {a} → {b}, so that period's charges
                          and reimbursements would never be counted.
                        </li>
                      ))}
                      {gate.overlapping_runs.map(([a, b]) => (
                        <li key={`over-${a}-${b}`}>
                          <strong>Overlap</strong>: the saved run {a} → {b} overlaps this one, so its
                          balance won't carry into this run.
                        </li>
                      ))}
                    </ul>
                  </>
                )}
                <div className="mapping-actions">
                  <button className="ghost" onClick={() => setGate(null)} disabled={busy}>
                    Cancel
                  </button>
                  <button className="btn-primary" onClick={() => run(true, gate.win)} disabled={busy}>
                    {busy ? "Running…" : "Run anyway"}
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="recon-side-title">Saved runs</div>
          {runs === null ? (
            <p className="muted">Loading…</p>
          ) : runs.length === 0 ? (
            <p className="muted">No runs yet — run your first period above.</p>
          ) : (
            <div className="recon-run-list">
              {runs.map((r) => (
                <button
                  key={r.id}
                  className={`recon-run-item${detail?.id === r.id ? " active" : ""}`}
                  onClick={() => view(r.id)}
                >
                  <span className="recon-run-window">{windowLabel(r.window_start, r.window_end)}</span>
                  <BalanceText owedCents={r.total_closing_cents} short />
                  <span className="muted recon-run-meta">
                    {r.entity_count} building{r.entity_count === 1 ? "" : "s"}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>

        <div className="recon-main">
          {detail ? (
            <RunReport
              detail={detail}
              busy={busy}
              onRerun={() => run(false, [detail.window_start, detail.window_end])}
              onDelete={() => setConfirmDelete(detail)}
              onUpdated={(d) => {
                setDetail(d);
                loadRuns(); // the running totals in the runs list change too
              }}
              onError={setError}
            />
          ) : (
            <div className="recon-empty muted">Pick a saved run, or run a new period.</div>
          )}
        </div>
      </div>

      {confirmDelete && (
        <ConfirmDialog
          title={`Delete the ${windowLabel(confirmDelete.window_start, confirmDelete.window_end)} run?`}
          message="Its results and write-offs are removed, and later runs' opening balances are recomputed. Your transactions aren't touched; you can run the period again."
          confirmLabel="Delete run"
          danger
          busy={busy}
          onConfirm={() => remove(confirmDelete)}
          onCancel={() => setConfirmDelete(null)}
        />
      )}
    </div>
  );
}

function RunReport({
  detail,
  busy,
  onRerun,
  onDelete,
  onUpdated,
  onError,
}: {
  detail: ReconRunDetail;
  busy: boolean;
  onRerun: () => void;
  onDelete: () => void;
  onUpdated: (d: ReconRunDetail) => void;
  onError: (msg: string) => void;
}) {
  const [drill, setDrill] = useState<ReconEntityResult | null>(null);
  const [writeOff, setWriteOff] = useState<ReconEntityResult | null>(null);
  const sum = (k: keyof ReconEntityResult) =>
    detail.entities.reduce((a, e) => a + (e[k] as number), 0);

  // Keep an open side panel in sync after a write-off / undo reloads the run.
  useEffect(() => {
    if (drill) setDrill(detail.entities.find((e) => e.cost_center_id === drill.cost_center_id) ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail]);

  return (
    <div className="recon-report">
      <header className="recon-report-head">
        <div>
          <h3>{windowLabel(detail.window_start, detail.window_end)}</h3>
          <span className="muted">
            {detail.window_start} → {detail.window_end} · run{" "}
            {new Date(detail.created_at).toLocaleDateString()}
          </span>
        </div>
        <div className="recon-report-actions">
          <button className="ghost" onClick={onRerun} disabled={busy} title="Recompute with the latest data">
            ↻ Re-run
          </button>
          <button className="ghost danger" onClick={onDelete} disabled={busy}>
            Delete
          </button>
        </div>
      </header>

      <div className="recon-tiles">
        <div className="recon-tile">
          <div className="recon-tile-label">Opening</div>
          {/* Carried in from the previous run — a balance, so in words too. */}
          <BalanceText owedCents={sum("opening_cents")} className="recon-tile-value" />
        </div>
        <Tile label="Charges" cents={sum("charges_cents")} />
        <Tile label="Reimbursed" cents={sum("reimbursements_cents")} />
        <Tile label="Written off" cents={sum("writeoff_cents")} />
        <div className="recon-tile recon-tile-balance">
          <div className="recon-tile-label">Balance</div>
          <BalanceText owedCents={detail.total_closing_cents} className="recon-tile-value" />
        </div>
      </div>

      {detail.entities.length === 0 ? (
        <p className="muted">No building activity or carried balance in this window.</p>
      ) : (
        <div className="list-scroll">
          <table className="ctable recon-report-table">
            <thead>
              <tr>
                <th>Building</th>
                <th className="num">Opening</th>
                <th className="num">Charges</th>
                <th className="num">Reimbursed</th>
                <th className="num">Written off</th>
                <th>Balance</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {detail.entities.map((e) => (
                <tr key={e.cost_center_id} className="recon-entity" onClick={() => setDrill(e)}>
                  <td className="recon-entity-name">{e.name}</td>
                  <td className="num nowrap">
                    {e.opening_cents ? <BalanceText owedCents={e.opening_cents} short /> : "—"}
                  </td>
                  <td className="num">{formatCents(e.charges_cents)}</td>
                  <td className="num">{formatCents(e.reimbursements_cents)}</td>
                  <td className="num">{e.writeoff_cents ? formatCents(e.writeoff_cents) : "—"}</td>
                  <td className="nowrap">
                    <BalanceText owedCents={e.closing_cents} />
                  </td>
                  <td className="recon-entity-actions" onClick={(ev) => ev.stopPropagation()}>
                    <button className="ghost" onClick={() => setDrill(e)}>
                      Details
                    </button>
                    {e.closing_cents > 0 && (
                      <button className="ghost" disabled={busy} onClick={() => setWriteOff(e)}>
                        Write off
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {drill && (
        <EntityDrill
          runId={detail.id}
          entity={drill}
          onClose={() => setDrill(null)}
          onWriteOff={() => setWriteOff(drill)}
          onUpdated={onUpdated}
          onError={onError}
        />
      )}
      {writeOff && (
        <WriteOffDialog
          runId={detail.id}
          entity={writeOff}
          onClose={() => setWriteOff(null)}
          onUpdated={(d) => {
            setWriteOff(null);
            onUpdated(d);
          }}
        />
      )}
    </div>
  );
}

function Tile({ label, cents }: { label: string; cents: number }) {
  return (
    <div className="recon-tile">
      <div className="recon-tile-label">{label}</div>
      <div className="recon-tile-value">{cents ? formatCents(cents) : "—"}</div>
    </div>
  );
}

// Forgive part (or all) of a building's balance so it stops rolling forward.
function WriteOffDialog({
  runId,
  entity,
  onClose,
  onUpdated,
}: {
  runId: number;
  entity: ReconEntityResult;
  onClose: () => void;
  onUpdated: (d: ReconRunDetail) => void;
}) {
  const [amount, setAmount] = useState((entity.closing_cents / 100).toFixed(2));
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cents = Math.round(parseFloat(amount || "0") * 100);
  const valid = Number.isFinite(cents) && cents > 0 && cents <= entity.closing_cents;

  async function save() {
    if (!valid) return;
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        await api.addReconWriteoff(runId, {
          cost_center_id: entity.cost_center_id,
          amount_cents: cents,
          reason: reason.trim() || null,
        }),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <Dialog
      title={`Write off for ${entity.name}`}
      onClose={onClose}
      actions={
        <>
          <button className="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </button>
          <button className="btn-primary" onClick={save} disabled={busy || !valid}>
            {busy ? "Saving…" : `Write off ${valid ? formatCents(cents) : ""}`}
          </button>
        </>
      }
    >
      <p className="panel-help">
        <BalanceText owedCents={entity.closing_cents} /> in this run. A write-off stops that much
        from rolling forward to later runs; you can undo it from the building's details.
      </p>
      {error && <div className="panel-error">{error}</div>}
      <label className="dialog-field">
        <span>Amount ($)</span>
        <input
          className="field"
          inputMode="decimal"
          value={amount}
          onChange={(e) => setAmount(e.target.value)}
          autoFocus
        />
      </label>
      {!valid && amount.trim() !== "" && (
        <div className="panel-error">
          Enter an amount between $0.01 and {formatCents(entity.closing_cents)}.
        </div>
      )}
      <label className="dialog-field">
        <span>Reason (optional)</span>
        <input
          className="field"
          value={reason}
          placeholder="e.g. agreed with the management company"
          onChange={(e) => setReason(e.target.value)}
        />
      </label>
    </Dialog>
  );
}

// One building's transactions + write-offs for a run, in a side panel.
function EntityDrill({
  runId,
  entity,
  onClose,
  onWriteOff,
  onUpdated,
  onError,
}: {
  runId: number;
  entity: ReconEntityResult;
  onClose: () => void;
  onWriteOff: () => void;
  onUpdated: (d: ReconRunDetail) => void;
  onError: (msg: string) => void;
}) {
  const [txns, setTxns] = useState<ReconDrillTxn[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [undoing, setUndoing] = useState<ReconWriteoff | null>(null);

  useEffect(() => {
    setTxns(null);
    api
      .reconEntityTransactions(runId, entity.cost_center_id)
      .then(setTxns)
      .catch(() => setTxns([]));
  }, [runId, entity.cost_center_id]);

  async function undo(w: ReconWriteoff) {
    setBusy(true);
    try {
      await api.deleteReconWriteoff(w.id);
      setUndoing(null);
      onUpdated(await api.getReconRun(runId));
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SidePanel
      title={entity.name}
      subtitle={<BalanceText owedCents={entity.closing_cents} />}
      onClose={onClose}
    >
      <div className="recon-drill-summary">
        <span>
          Opening: <BalanceText owedCents={entity.opening_cents} short />
        </span>
        <span>
          Charges {formatCents(entity.charges_cents)} ({entity.charge_count})
        </span>
        <span>
          Reimbursed {formatCents(entity.reimbursements_cents)} ({entity.reimbursement_count})
        </span>
      </div>
      {entity.closing_cents > 0 && (
        <button className="ghost" onClick={onWriteOff} disabled={busy}>
          Write off…
        </button>
      )}

      {entity.writeoffs.length > 0 && (
        <div className="recon-writeoffs">
          <strong>Written off in this run</strong>
          <ul>
            {entity.writeoffs.map((w) => (
              <li key={w.id}>
                {formatCents(w.amount_cents)}
                {w.reason ? ` — ${w.reason}` : ""}{" "}
                <button className="ghost" disabled={busy} onClick={() => setUndoing(w)}>
                  Undo
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      <h4 className="recon-drill-title">Transactions in this window</h4>
      {txns === null ? (
        <p className="muted">Loading…</p>
      ) : txns.length === 0 ? (
        <p className="muted">None — the balance was carried forward.</p>
      ) : (
        <table className="ctable">
          <thead>
            <tr>
              <th>Date</th>
              <th>Description</th>
              <th>Account</th>
              <th className="num">Amount</th>
            </tr>
          </thead>
          <tbody>
            {txns.map((t) => (
              <tr key={t.id}>
                <td className="nowrap">{t.posted_date}</td>
                <td>{t.merchant ?? t.description_raw}</td>
                <td className="muted">{t.account_display_name}</td>
                <td className={`num ${t.amount_cents < 0 ? "neg" : "pos"}`}>
                  {formatCents(t.amount_cents)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {undoing && (
        <ConfirmDialog
          title="Undo this write-off?"
          message={`${formatCents(undoing.amount_cents)} goes back into ${entity.name}'s balance and rolls forward again.`}
          confirmLabel="Undo write-off"
          busy={busy}
          onConfirm={() => undo(undoing)}
          onCancel={() => setUndoing(null)}
        />
      )}
    </SidePanel>
  );
}
