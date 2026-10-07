// Reconciliation (Phase 2) — the central reimbursement account.
//
// Chunk A: set up the one central (bank) account, then import its statement.
// Deposits are auto-attributed to buildings (matched by description) and tagged
// as reimbursements, so each building's running tally in Dashboards moves toward
// settled. Formal reconciliation runs + a report view arrive in the next chunk.

import { Fragment, useEffect, useState } from "react";
import {
  api,
  formatCents,
  type Account,
  type CostCenter,
  type DepositMapEntry,
  type ReconCoverageGap,
  type ReconDrillTxn,
  type ReconRunDetail,
  type ReconRunSummary,
  type ReconSplitInfo,
  type UnmatchedDeposit,
} from "../api";
import { CentralTagEditor } from "./CentralTagEditor";
import { ImportPanel } from "./ImportPanel";
import { SortHeader, cycleSort, type SortState } from "./common/TableSort";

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
      <ImportPanel account={central} onImported={bump} />
      <AttributeDeposits centralId={central.id} reloadKey={reloadKey} onChanged={bump} />
      <MoneyOutToReview centralId={central.id} reloadKey={reloadKey} onChanged={bump} />
      <DepositSplits reloadKey={reloadKey} onChanged={bump} />
      <DepositAttributionRules reloadKey={reloadKey} />
      <ReconciliationRuns />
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

  if (deposits === null) return null;

  return (
    <div className="panel">
      <h2>Deposits to attribute</h2>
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
        <table className="ctable">
          <thead>
            <tr>
              <th>Date</th>
              <th>Description</th>
              <th className="num">Amount</th>
              <th>Assign to building</th>
            </tr>
          </thead>
          <tbody>
            {deposits.map((d) => (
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

  if (rows === null) return null;

  return (
    <div className="panel">
      <h2>Money out to review</h2>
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
        <table className="ctable">
          <thead>
            <tr>
              <th>Date</th>
              <th>Description</th>
              <th className="num">Amount</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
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
    if (
      !window.confirm(
        "Undo this split? The per-building portions are removed and the original deposit returns to " +
          "the attribution queue.",
      )
    )
      return;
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
    if (
      !window.confirm(
        "Forget this deposit rule? Deposits it attributed go back to Needs-Review for you to reassign.",
      )
    )
      return;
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

// ─── Reconciliation runs + report (chunk B) ────────────────────────────────────

function statusLabel(e: { status: string; closing_cents: number }): string {
  if (e.status === "settled") return "settled";
  if (e.status === "overpaid") return `overpaid ${formatCents(-e.closing_cents)}`;
  return `${formatCents(e.closing_cents)} owed`;
}

function ReconciliationRuns() {
  const [runs, setRuns] = useState<ReconRunSummary[] | null>(null);
  const [start, setStart] = useState(isoDaysAgo(90));
  const [end, setEnd] = useState(isoToday());
  const [detail, setDetail] = useState<ReconRunDetail | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Non-null → the coverage gate stopped the run; show the gaps + "Run anyway".
  const [coverageGaps, setCoverageGaps] = useState<ReconCoverageGap[] | null>(null);

  function loadRuns() {
    api.listReconRuns().then(setRuns).catch((e: Error) => setError(e.message));
  }
  useEffect(loadRuns, []);

  async function run(ignoreCoverage = false) {
    setBusy(true);
    setError(null);
    try {
      // Gate on statement coverage first (unless the operator said run anyway).
      if (!ignoreCoverage) {
        const { gaps } = await api.reconCoverageCheck({ window_start: start, window_end: end });
        if (gaps.length > 0) {
          setCoverageGaps(gaps);
          return;
        }
      }
      const d = await api.createReconRun({
        window_start: start,
        window_end: end,
        ignore_coverage: ignoreCoverage,
      });
      setCoverageGaps(null);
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
        the reimbursements deposited. Any balance left <strong>rolls forward</strong> into the next
        run's <strong>opening</strong> — so run consecutive periods (e.g. month by month) and each
        building's <strong>balance</strong> is the running total still owed. If a balance won't be
        collected, <strong>write it off</strong> so it stops carrying forward. Runs are saved so you
        can revisit them.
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
        <button onClick={() => run(false)} disabled={busy || !start || !end}>
          {busy ? "Running…" : "Run reconciliation"}
        </button>
      </div>

      {coverageGaps && coverageGaps.length > 0 && (
        <div className="recon-coverage-gate">
          <p className="panel-help">
            <strong>Some accounts don't have statements covering this window.</strong> Reconciling
            now could miss charges or reimbursements. Import the missing statements, or run anyway.
          </p>
          <ul className="recon-gap-list">
            {coverageGaps.map((g) => (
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
          <div className="mapping-actions">
            <button className="ghost" onClick={() => setCoverageGaps(null)} disabled={busy}>
              Cancel
            </button>
            <button onClick={() => run(true)} disabled={busy}>
              {busy ? "Running…" : "Run anyway"}
            </button>
          </div>
        </div>
      )}

      {runs && runs.length > 0 && (
        <table className="ctable recon-runs">
          <thead>
            <tr>
              <th>Window</th>
              <th className="num">Buildings</th>
              <th className="num">Balance</th>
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
                <td className="num">{formatCents(r.total_closing_cents)}</td>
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

      {detail && (
        <RunReport
          detail={detail}
          onUpdated={(d) => {
            setDetail(d);
            loadRuns(); // the running totals in the runs list change too
          }}
          onError={setError}
        />
      )}
    </div>
  );
}

function RunReport({
  detail,
  onUpdated,
  onError,
}: {
  detail: ReconRunDetail;
  onUpdated: (d: ReconRunDetail) => void;
  onError: (msg: string) => void;
}) {
  return (
    <div className="recon-report">
      <h3>
        {detail.window_start} → {detail.window_end}
        <span className="muted"> · balance {formatCents(detail.total_closing_cents)}</span>
      </h3>
      {detail.entities.length === 0 ? (
        <p className="muted">No building activity or carried balance in this window.</p>
      ) : (
        <table className="ctable recon-report-table">
          <thead>
            <tr>
              <th></th>
              <th>Building</th>
              <th className="num">Opening</th>
              <th className="num">Charges</th>
              <th className="num">Reimbursed</th>
              <th className="num">Written off</th>
              <th className="num">Balance</th>
              <th>Status</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {detail.entities.map((e) => (
              <EntityRow
                key={e.cost_center_id}
                runId={detail.id}
                entity={e}
                onUpdated={onUpdated}
                onError={onError}
              />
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
  onUpdated,
  onError,
}: {
  runId: number;
  entity: ReconRunDetail["entities"][number];
  onUpdated: (d: ReconRunDetail) => void;
  onError: (msg: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const [txns, setTxns] = useState<ReconDrillTxn[] | null>(null);
  const [busy, setBusy] = useState(false);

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

  // Write off the whole current balance so it stops rolling forward. One prompt
  // doubles as confirm + optional reason (cancel = null → abort).
  async function writeOff() {
    const reason = window.prompt(
      `Write off the ${formatCents(entity.closing_cents)} balance for ${entity.name}? It will ` +
        `no longer roll forward to future runs. Enter an optional reason, or leave blank:`,
      "",
    );
    if (reason === null) return;
    setBusy(true);
    try {
      onUpdated(
        await api.addReconWriteoff(runId, {
          cost_center_id: entity.cost_center_id,
          amount_cents: entity.closing_cents,
          reason: reason || null,
        }),
      );
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function undoWriteoff(id: number) {
    if (!window.confirm("Undo this write-off? The balance rolls forward again.")) return;
    setBusy(true);
    try {
      await api.deleteReconWriteoff(id);
      onUpdated(await api.getReconRun(runId));
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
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
        <td className="num">{entity.opening_cents ? formatCents(entity.opening_cents) : "—"}</td>
        <td className="num">{formatCents(entity.charges_cents)}</td>
        <td className="num">{formatCents(entity.reimbursements_cents)}</td>
        <td className="num">
          {entity.writeoff_cents ? formatCents(entity.writeoff_cents) : "—"}
        </td>
        <td className="num">{formatCents(entity.closing_cents)}</td>
        <td>
          <span className={`recon-badge recon-${entity.status}`}>{statusLabel(entity)}</span>
        </td>
        <td className="actions">
          {entity.closing_cents > 0 && (
            <button className="ghost" disabled={busy} onClick={writeOff}>
              Write off
            </button>
          )}
        </td>
      </tr>
      {open && (
        <tr>
          <td colSpan={9} className="recon-drill">
            {entity.writeoffs.length > 0 && (
              <div className="recon-writeoffs">
                <strong>Written off in this run</strong>
                <ul>
                  {entity.writeoffs.map((w) => (
                    <li key={w.id}>
                      {formatCents(w.amount_cents)}
                      {w.reason ? ` — ${w.reason}` : ""}{" "}
                      <button className="ghost" disabled={busy} onClick={() => undoWriteoff(w.id)}>
                        Undo
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {txns === null ? (
              <span className="muted">Loading…</span>
            ) : txns.length === 0 ? (
              <span className="muted">No transactions in this window (balance carried forward).</span>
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
