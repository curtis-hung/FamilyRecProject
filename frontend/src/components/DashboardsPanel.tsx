// Per-entity dashboards (slice 1A.11, §5.4).
//
// Left: a searchable list of cost centers (People + Buildings) that stays in view.
// Right, side by side: the selected entity's dashboard — for a building, its balance
// in words ("Owed to family" / "Overpaid", common/Balance.tsx) + a 90-day
// cumulative sparkline; for a person, spend-by-category
// over a window (30d / 90d / 1y / All) as a stacked bar; plus recent activity.
// Charts are lightweight inline SVG/CSS — no charting dependency.

import { useEffect, useMemo, useState } from "react";
import {
  api,
  formatCents,
  type CategorySpend,
  type EntityDetail,
  type EntitySummary,
  type SparkPoint,
} from "../api";
import { BalanceText } from "./common/Balance";

const PALETTE = [
  "#4f8cff", "#e0b341", "#4caf73", "#c77dff", "#ff6b6b",
  "#3bc9db", "#ffa94d", "#9775fa", "#69db7c", "#ff8787",
];

// The window presets that drive BOTH spend-by-category and recent activity.
// days = 0 means all-time. Defined here (not from detail.windows) so the
// selector also shows for business entities, which don't compute spend windows.
const WINDOW_OPTIONS: { days: number; label: string }[] = [
  { days: 30, label: "30d" },
  { days: 90, label: "90d" },
  { days: 365, label: "1y" },
  { days: 0, label: "All" },
];

function windowCutoffIso(windowDays: number): string | null {
  if (windowDays === 0) return null; // all-time
  const d = new Date();
  d.setDate(d.getDate() - windowDays);
  return d.toISOString().slice(0, 10);
}

function isoToday(): string {
  return new Date().toISOString().slice(0, 10);
}

// Presets (30d/90d/1y/All) + a Custom date range. Global state (in the panel), so
// the choice carries across entities. Custom mode reveals two date inputs and
// re-fetches the detail scoped to the range.
function WindowPicker({
  windowDays,
  range,
  onWindowDays,
  onRange,
}: {
  windowDays: number;
  range: { start: string; end: string } | null;
  onWindowDays: (d: number) => void;
  onRange: (r: { start: string; end: string } | null) => void;
}) {
  return (
    <div className="dash-window-picker">
      <div className="dash-windows">
        {WINDOW_OPTIONS.map((w) => (
          <button
            key={w.days}
            className={`preset${!range && w.days === windowDays ? " active" : ""}`}
            onClick={() => {
              onRange(null);
              onWindowDays(w.days);
            }}
          >
            {w.label}
          </button>
        ))}
        <button
          className={`preset${range ? " active" : ""}`}
          onClick={() => onRange(range ?? { start: windowCutoffIso(90)!, end: isoToday() })}
        >
          Custom
        </button>
      </div>
      {range && (
        <div className="dash-custom-range">
          <input
            type="date"
            value={range.start}
            max={range.end || undefined}
            onChange={(e) => onRange({ ...range, start: e.target.value })}
          />
          <span className="muted">→</span>
          <input
            type="date"
            value={range.end}
            min={range.start || undefined}
            onChange={(e) => onRange({ ...range, end: e.target.value })}
          />
        </div>
      )}
    </div>
  );
}

export function DashboardsPanel({ active = true }: { active?: boolean }) {
  const [summaries, setSummaries] = useState<EntitySummary[] | null>(null);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [detail, setDetail] = useState<EntityDetail | null>(null);
  const [windowDays, setWindowDays] = useState(90);
  // A custom date range (null = use the preset windowDays). Global like windowDays,
  // so it persists as you click between entities.
  const [range, setRange] = useState<{ start: string; end: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");

  useEffect(() => {
    if (!active) return;
    api
      .listDashboards()
      .then((rows) => {
        setSummaries(rows);
        setSelectedId((cur) => cur ?? rows[0]?.cost_center_id ?? null);
      })
      .catch((e: Error) => setError(e.message));
  }, [active]);

  useEffect(() => {
    if (selectedId == null) {
      setDetail(null);
      return;
    }
    setDetail(null);
    api
      .getDashboard(selectedId, range ?? undefined)
      .then(setDetail)
      .catch((e: Error) => setError(e.message));
  }, [selectedId, range]);

  // Re-fetch the summary list (flag dots) and the open detail (banner) after a
  // threshold change so both reflect it immediately.
  async function reload() {
    try {
      setSummaries(await api.listDashboards());
      if (selectedId != null) setDetail(await api.getDashboard(selectedId, range ?? undefined));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const q = search.trim().toLowerCase();
  const shown = (summaries ?? []).filter((e) => !q || e.name.toLowerCase().includes(q));
  const people = shown.filter((e) => e.kind === "personal");
  const buildings = shown.filter((e) => e.kind === "business");

  if (summaries === null) {
    return (
      <div className="panel">
        <p className="muted">{error ?? "Loading…"}</p>
      </div>
    );
  }

  return (
    <div className="panel dash-panel">
      <aside className="dash-list">
        <input
          type="search"
          className="list-search dash-search"
          placeholder="Search people & buildings…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {error && <div className="panel-error">{error}</div>}
        <DashGroup title="People" items={people} selectedId={selectedId} onSelect={setSelectedId} />
        <DashGroup title="Buildings" items={buildings} selectedId={selectedId} onSelect={setSelectedId} />
        {summaries.length === 0 && <p className="muted">No cost centers yet.</p>}
        {summaries.length > 0 && shown.length === 0 && (
          <p className="muted">No match for "{search}".</p>
        )}
      </aside>
      <section className="dash-detail">
        {detail == null ? (
          <p className="muted">{selectedId == null ? "Pick an entity on the left." : "Loading…"}</p>
        ) : (
          <DashDetail
            detail={detail}
            windowDays={windowDays}
            range={range}
            onWindowDays={setWindowDays}
            onRange={setRange}
            onChanged={reload}
          />
        )}
      </section>
    </div>
  );
}

function DashGroup({
  title,
  items,
  selectedId,
  onSelect,
}: {
  title: string;
  items: EntitySummary[];
  selectedId: number | null;
  onSelect: (id: number) => void;
}) {
  if (items.length === 0) return null;
  return (
    <div className="dash-group">
      <h4 className="dash-group-title">{title}</h4>
      {items.map((e) => (
        <button
          key={e.cost_center_id}
          className={`dash-item${selectedId === e.cost_center_id ? " active" : ""}`}
          onClick={() => onSelect(e.cost_center_id)}
        >
          <span className="dash-item-name">
            {e.tally_flagged && (
              <span className="dash-flag-dot" title="Running tally out of expected range" />
            )}
            {e.name}
          </span>
          {e.kind === "business" ? (
            // Buildings: the balance in words (tally < 0 = owed to the family).
            <BalanceText owedCents={-e.headline_cents} short className="dash-item-amt" />
          ) : (
            <span className="dash-item-amt">{formatCents(e.headline_cents)}</span>
          )}
        </button>
      ))}
    </div>
  );
}

function DashDetail({
  detail,
  windowDays,
  range,
  onWindowDays,
  onRange,
  onChanged,
}: {
  detail: EntityDetail;
  windowDays: number;
  range: { start: string; end: string } | null;
  onWindowDays: (d: number) => void;
  onRange: (r: { start: string; end: string } | null) => void;
  onChanged: () => void;
}) {
  const business = detail.kind === "business";

  // Which spend window (personal) + recent list to show: a custom range (the
  // backend already scoped it) or a preset (filtered client-side).
  const win = useMemo(
    () =>
      range
        ? (detail.custom_window ?? undefined)
        : (detail.windows.find((w) => w.days === windowDays) ?? detail.windows[0]),
    [detail, windowDays, range],
  );
  const winLabel = range
    ? `${range.start} → ${range.end}`
    : (WINDOW_OPTIONS.find((w) => w.days === windowDays)?.label ?? "");

  const recentFiltered = useMemo(() => {
    if (range) return detail.recent; // backend scoped it to the range already
    const cutoff = windowCutoffIso(windowDays);
    return cutoff ? detail.recent.filter((r) => r.posted_date >= cutoff) : detail.recent;
  }, [detail.recent, windowDays, range]);

  return (
    <>
      <header className="dash-head">
        <div>
          <h2>{detail.name}</h2>
          <span className="badge">{business ? "Business" : "Personal"}</span>
          {detail.last_activity && (
            <span className="muted"> · last activity {detail.last_activity}</span>
          )}
          <span className="muted"> · {detail.txn_count} transactions</span>
        </div>
        {/* Window control sits next to the name (not the panel top) so it's in
            view without scrolling. State is global — it carries across entities. */}
        <WindowPicker
          windowDays={windowDays}
          range={range}
          onWindowDays={onWindowDays}
          onRange={onRange}
        />
      </header>

      {business ? (
        <div className="dash-card">
          {detail.tally_flagged && (
            <div className="dash-tally-banner">
              ⚠️ Out of expected range —{" "}
              {detail.tally_cents > 0
                ? "this building is overpaid."
                : `owed more than the ${formatCents(detail.tally_threshold_cents ?? 0)} alert threshold.`}
            </div>
          )}
          <div className="dash-tally-row">
            <div>
              <div className="dash-tally-label">Balance</div>
              {/* tally < 0 = the management company owes the family. */}
              <BalanceText owedCents={-detail.tally_cents} className="dash-tally" />
              <div className="muted dash-tally-help">
                {detail.tally_cents < 0
                  ? "Charges not yet reimbursed."
                  : detail.tally_cents > 0
                    ? "Reimbursed more than was charged — worth a look."
                    : "Fully reimbursed."}
                {detail.reconciliation_start_date &&
                  ` Counting from ${detail.reconciliation_start_date} (change it under People & Buildings).`}
              </div>
            </div>
            <Sparkline points={detail.cumulative} negative={detail.tally_cents < 0} />
          </div>
          <ThresholdEditor detail={detail} onChanged={onChanged} />
        </div>
      ) : (
        <div className="dash-card">
          <div className="dash-tally-label">Spend by category · {winLabel}</div>
          <div className="dash-total muted">Total spend: {formatCents(win?.total_cents ?? 0)}</div>
          <StackedBar cats={win?.by_category ?? []} total={win?.total_cents ?? 0} />
        </div>
      )}

      <div className="dash-card">
        <div className="dash-tally-label">Recent activity · {winLabel}</div>
        {recentFiltered.length === 0 ? (
          <p className="muted">Nothing in this window.</p>
        ) : (
          <table className="ctable">
            <thead>
              <tr>
                <th></th>
                <th>Date</th>
                <th>Merchant</th>
                <th>Category</th>
                <th className="num">Amount</th>
              </tr>
            </thead>
            <tbody>
              {recentFiltered.map((r) => (
                <tr key={r.id}>
                  <td>
                    <span className={`flag-pill flag-${r.flag}`} />
                  </td>
                  <td>{r.posted_date}</td>
                  <td>{r.merchant ?? "—"}</td>
                  <td>{r.category_name}</td>
                  <td className={`num ${r.amount_cents < 0 ? "neg" : "pos"}`}>
                    {formatCents(r.amount_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

function ThresholdEditor({ detail, onChanged }: { detail: EntityDetail; onChanged: () => void }) {
  const threshold = detail.tally_threshold_cents;
  const initial = threshold != null ? (threshold / 100).toString() : "";
  const [value, setValue] = useState(initial);
  const [busy, setBusy] = useState(false);
  // Reset the field when switching buildings or after a save reloads the detail.
  useEffect(() => {
    setValue(threshold != null ? (threshold / 100).toString() : "");
  }, [detail.cost_center_id, threshold]);

  async function save() {
    const trimmed = value.trim();
    const cents = trimmed === "" ? null : Math.round(parseFloat(trimmed) * 100);
    if (cents !== null && (Number.isNaN(cents) || cents < 0)) return;
    setBusy(true);
    try {
      await api.patchCostCenter(detail.cost_center_id, { tally_threshold_cents: cents });
      onChanged();
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="dash-threshold">
      <label>
        Alert threshold{" "}
        <span className="dash-threshold-input">
          $
          <input
            type="number"
            min={0}
            step="1"
            placeholder="none"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
        </span>
      </label>
      <button className="ghost" onClick={save} disabled={busy || value === initial}>
        {busy ? "Saving…" : "Save"}
      </button>
      <span className="muted dash-threshold-help">
        Flags this building red when it's owed more than this (or overpaid). Blank = no alert.
      </span>
    </div>
  );
}

function Sparkline({ points, negative }: { points: SparkPoint[]; negative: boolean }) {
  if (points.length < 2) return <span className="muted">Not enough history yet.</span>;
  const w = 260;
  const h = 56;
  const pad = 6;
  const ys = points.map((p) => p.cents);
  const minY = Math.min(...ys, 0);
  const maxY = Math.max(...ys, 0);
  const range = maxY - minY || 1;
  const x = (i: number) => pad + (i / (points.length - 1)) * (w - 2 * pad);
  const y = (v: number) => h - pad - ((v - minY) / range) * (h - 2 * pad);
  const d = points.map((p, i) => `${i === 0 ? "M" : "L"}${x(i).toFixed(1)},${y(p.cents).toFixed(1)}`).join(" ");
  return (
    <svg className="spark" viewBox={`0 0 ${w} ${h}`} width={w} height={h} role="img" aria-label="90-day trend">
      <line className="spark-zero" x1={pad} x2={w - pad} y1={y(0)} y2={y(0)} />
      <path className={`spark-line${negative ? " neg" : ""}`} d={d} fill="none" />
    </svg>
  );
}

function StackedBar({ cats, total }: { cats: CategorySpend[]; total: number }) {
  if (total <= 0 || cats.length === 0) return <p className="muted">No spend in this window.</p>;
  return (
    <div className="stack">
      <div className="stack-bar">
        {cats.map((c, i) => (
          <div
            key={c.name}
            className="stack-seg"
            style={{ width: `${(c.spend_cents / total) * 100}%`, background: PALETTE[i % PALETTE.length] }}
            title={`${c.name}: ${formatCents(c.spend_cents)}`}
          />
        ))}
      </div>
      <ul className="stack-legend">
        {cats.map((c, i) => (
          <li key={c.name}>
            <span className="stack-dot" style={{ background: PALETTE[i % PALETTE.length] }} />
            {c.name}{" "}
            <span className="muted">
              {formatCents(c.spend_cents)} ({Math.round((c.spend_cents / total) * 100)}%)
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
