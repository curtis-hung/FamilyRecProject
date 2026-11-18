// A building's balance over time (Dashboards; replaces the old sparkline,
// 2026-11-03). The old one always plotted the last 12 weeks ending today, so
// statements older than that drew a flat line with no labels.
//
// The backend sends one point per day the balance changed (signed tally:
// negative = owed to the family). This plots the selected window as a step line
// of "owed to the family" (up = more owed), with a zero ("settled") line and
// labelled amounts and dates.
//
// Hover: the cursor follows the mouse exactly and reads out the balance on that
// day. Each jump in the line is a day with transactions; near one, it's marked,
// and clicking it calls `onPickDate` (the dashboard then filters its Activity
// table to that day).

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { formatCents, type SparkPoint } from "../api";
import { balanceWords } from "./common/Balance";

const H = 200; // the chart is drawn at its container's real width (measured), this tall
const PAD = { left: 78, right: 14, top: 14, bottom: 26 };
const SNAP_PX = 14; // how close (in chart units) the mouse must be to a jump to pick it

type Pt = { t: number; date: string; owed: number; change: boolean };

function ms(iso: string): number {
  return new Date(`${iso}T00:00:00`).getTime();
}
function isoOf(t: number): string {
  const d = new Date(t);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function BalanceChart({
  points,
  start,
  end,
  onPickDate,
}: {
  points: SparkPoint[];
  /** Window start (ISO date) or null for all-time. */
  start: string | null;
  /** Window end (ISO date). */
  end: string;
  /** Called with a day's date when the operator clicks that day's jump. */
  onPickDate?: (date: string) => void;
}) {
  const svgRef = useRef<SVGSVGElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  // Draw at the container's actual pixel width, so the chart fills the card
  // (a fixed-shape drawing got letterboxed on wide screens) and text stays crisp.
  const [W, setW] = useState(720);
  const [mouseX, setMouseX] = useState<number | null>(null);

  const series = useMemo<Pt[]>(() => {
    if (points.length === 0) return [];
    const from = start ?? points[0].date;
    const before = points.filter((p) => p.date < from);
    const inside = points.filter((p) => p.date >= from && p.date <= end);
    const opening = before.length ? before[before.length - 1].cents : 0;
    const out: Pt[] = [{ t: ms(from), date: from, owed: -opening, change: false }];
    for (const p of inside) {
      const owed = -p.cents;
      // A real jump = the balance moved that day (not the synthetic start/end points).
      out.push({ t: ms(p.date), date: p.date, owed, change: owed !== out[out.length - 1].owed });
    }
    const last = out[out.length - 1];
    if (last.date < end) out.push({ t: ms(end), date: end, owed: last.owed, change: false });
    return out;
  }, [points, start, end]);

  // The chart only exists when there's history to draw; (re)measure whenever it
  // appears — once before the first paint (no narrow flash), then on resizes.
  const ready = series.length >= 2 && series[0].t !== series[series.length - 1].t;
  useLayoutEffect(() => {
    const w = wrapRef.current?.clientWidth;
    if (ready && w) setW(Math.max(320, Math.round(w)));
  }, [ready]);
  useEffect(() => {
    const el = wrapRef.current;
    if (!ready || !el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(320, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, [ready]);

  if (!ready) {
    return <p className="muted">No balance history in this window.</p>;
  }

  const t0 = series[0].t;
  const t1 = series[series.length - 1].t;
  const vals = series.map((p) => p.owed);
  const lo = Math.min(0, ...vals);
  const hi = Math.max(0, ...vals);
  const span = hi - lo || 1;
  const plotW = W - PAD.left - PAD.right;
  const x = (t: number) => PAD.left + ((t - t0) / (t1 - t0)) * plotW;
  const y = (v: number) => PAD.top + ((hi - v) / span) * (H - PAD.top - PAD.bottom);
  const flat = vals.every((v) => v === vals[0]);

  // Step line: the balance holds until the next day it changes.
  let d = `M${x(series[0].t).toFixed(1)},${y(series[0].owed).toFixed(1)}`;
  for (let i = 1; i < series.length; i++) {
    d += ` H${x(series[i].t).toFixed(1)} V${y(series[i].owed).toFixed(1)}`;
  }
  const area = `${d} V${y(0).toFixed(1)} H${x(series[0].t).toFixed(1)} Z`;

  // Mouse → chart coordinates with the SVG's own transform, so it's exact at any
  // rendered size or letterboxing (the old maths assumed the drawing filled the
  // element's full width, which drifted once the chart hit its height cap).
  function toChartX(clientX: number, clientY: number): number | null {
    const svg = svgRef.current;
    const ctm = svg?.getScreenCTM();
    if (!svg || !ctm) return null;
    const pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    return pt.matrixTransform(ctm.inverse()).x;
  }
  function onMove(e: React.MouseEvent<SVGSVGElement>) {
    const vx = toChartX(e.clientX, e.clientY);
    setMouseX(vx == null ? null : Math.min(W - PAD.right, Math.max(PAD.left, vx)));
  }

  // What's under the mouse: the day, the balance in effect, and a nearby jump.
  let cursor: { t: number; owed: number; jump: Pt | null } | null = null;
  if (mouseX != null) {
    const t = t0 + ((mouseX - PAD.left) / plotW) * (t1 - t0);
    let owed = series[0].owed;
    for (const p of series) if (p.t <= t) owed = p.owed;
    let jump: Pt | null = null;
    for (const p of series) {
      if (!p.change) continue;
      const dist = Math.abs(x(p.t) - mouseX);
      if (dist <= SNAP_PX && (!jump || dist < Math.abs(x(jump.t) - mouseX))) jump = p;
    }
    cursor = { t: jump ? jump.t : t, owed: jump ? jump.owed : owed, jump };
  }

  const yLabel = (v: number) =>
    v === 0 ? "settled" : `${formatCents(Math.abs(v))} ${v > 0 ? "owed" : "over"}`;
  const clickable = !!(onPickDate && cursor?.jump);

  return (
    <div className="balance-chart" ref={wrapRef}>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${W} ${H}`}
        width={W}
        height={H}
        role="img"
        aria-label="Balance over time"
        className={clickable ? "bc-clickable" : undefined}
        onMouseMove={onMove}
        onMouseLeave={() => setMouseX(null)}
        onClick={() => cursor?.jump && onPickDate?.(cursor.jump.date)}
      >
        {/* Grid lines at the top, settled (0) and bottom — skipping a label that
            would sit on top of the zero line's. */}
        {[hi, 0, lo]
          .filter((v, i, a) => a.indexOf(v) === i)
          .filter((v) => v === 0 || Math.abs(y(v) - y(0)) >= 14)
          .map((v) => (
            <g key={v}>
              <line
                className={v === 0 ? "bc-zero" : "bc-grid"}
                x1={PAD.left}
                x2={W - PAD.right}
                y1={y(v)}
                y2={y(v)}
              />
              <text className="bc-label" x={PAD.left - 6} y={y(v) + 4} textAnchor="end">
                {yLabel(v)}
              </text>
            </g>
          ))}
        <path className="bc-area" d={area} />
        <path className="bc-line" d={d} fill="none" />
        <text className="bc-label" x={PAD.left} y={H - 6}>
          {series[0].date}
        </text>
        <text className="bc-label" x={W - PAD.right} y={H - 6} textAnchor="end">
          {series[series.length - 1].date}
        </text>
        {cursor && (
          <g pointerEvents="none">
            <line className="bc-cursor" x1={x(cursor.t)} x2={x(cursor.t)} y1={PAD.top} y2={H - PAD.bottom} />
            <circle
              className={cursor.jump ? "bc-dot bc-dot-jump" : "bc-dot"}
              cx={x(cursor.t)}
              cy={y(cursor.owed)}
              r={cursor.jump ? 5.5 : 3.5}
            />
          </g>
        )}
      </svg>
      <div className="bc-readout muted">
        {cursor ? (
          <>
            {cursor.jump ? cursor.jump.date : isoOf(cursor.t)}: <strong>{balanceWords(cursor.owed)}</strong>
            {cursor.jump && onPickDate && <> — click to see that day's transactions</>}
          </>
        ) : flat ? (
          <>No change in this window — {balanceWords(series[0].owed)} throughout.</>
        ) : (
          "Hover the chart to read the balance; click a jump to see its transactions."
        )}
      </div>
    </div>
  );
}
