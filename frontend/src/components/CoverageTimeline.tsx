// Per-card CSV coverage timeline (slice 1A.6).
//
// One horizontal track per credit card on a shared date axis: solid green bars
// for ranges we have a statement for, and a distinct red break for any gap.
// The data (merged spans + gaps) is computed server-side from each card's
// source-file coverage; this is the same coverage Phase 2 will gate reconcile
// windows on, surfaced early.

import type { CoverageResponse, CoverageSpan } from "../api";

const DAY_MS = 86_400_000;

function ts(iso: string): number {
  return new Date(iso).getTime();
}

// "YYYY-MM-DD" → "Jan 5, 2026" without timezone drift.
function fmt(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  return `${months[m - 1]} ${d}, ${y}`;
}

function monthTicks(minIso: string, maxIso: string): string[] {
  const [y0, m0] = minIso.split("-").map(Number);
  const [y1, m1] = maxIso.split("-").map(Number);
  const ticks: string[] = [];
  let y = y0;
  let m = m0;
  // Cap at 60 ticks so a multi-year range doesn't render hundreds of labels.
  while ((y < y1 || (y === y1 && m <= m1)) && ticks.length < 60) {
    ticks.push(`${y}-${String(m).padStart(2, "0")}-01`);
    m += 1;
    if (m > 12) {
      m = 1;
      y += 1;
    }
  }
  return ticks;
}

export function CoverageTimeline({ coverage }: { coverage: CoverageResponse }) {
  if (!coverage.min_date || !coverage.max_date) {
    return <p className="muted">No coverage yet — import a statement to see it here.</p>;
  }
  const min = ts(coverage.min_date);
  const max = ts(coverage.max_date) + DAY_MS; // extend to end of the last day
  const span = Math.max(max - min, DAY_MS);

  // pct of the axis; `end` is inclusive so we add a day to show its full width.
  const left = (iso: string) => ((ts(iso) - min) / span) * 100;
  const width = (s: CoverageSpan) => ((ts(s.end) + DAY_MS - ts(s.start)) / span) * 100;

  const ticks = monthTicks(coverage.min_date, coverage.max_date).filter((t) => {
    const p = left(t);
    return p >= 0 && p <= 100;
  });

  return (
    <div className="coverage">
      <div className="coverage-axis-labels">
        <span>{fmt(coverage.min_date)}</span>
        <span>{fmt(coverage.max_date)}</span>
      </div>
      <div className="coverage-rows">
        {coverage.accounts.map((a) => (
          <div className="coverage-row" key={a.account_id}>
            <div className="coverage-name" title={a.account_display_name}>
              {a.account_display_name}
            </div>
            <div className="coverage-track">
              {ticks.map((t) => (
                <div key={t} className="coverage-tick" style={{ left: `${left(t)}%` }} />
              ))}
              {a.covered.length === 0 && <div className="coverage-empty">no statements</div>}
              {a.covered.map((s, i) => (
                <div
                  key={`c${i}`}
                  className="coverage-bar covered"
                  style={{ left: `${left(s.start)}%`, width: `${width(s)}%` }}
                  title={`Covered: ${fmt(s.start)} – ${fmt(s.end)}`}
                />
              ))}
              {a.gaps.map((s, i) => (
                <div
                  key={`g${i}`}
                  className="coverage-bar gap"
                  style={{ left: `${left(s.start)}%`, width: `${width(s)}%` }}
                  title={`Gap (no statement): ${fmt(s.start)} – ${fmt(s.end)}`}
                />
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="coverage-legend">
        <span>
          <i className="swatch covered" /> covered
        </span>
        <span>
          <i className="swatch gap" /> gap (missing)
        </span>
      </div>
    </div>
  );
}
