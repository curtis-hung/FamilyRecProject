// A panel's help text: a one-line summary, with the rest behind "More…"
// (UI overhaul 2026-10-08). Several panels opened with 5–9 lines of
// instructions that pushed the actual controls down on every visit.

import { useState, type ReactNode } from "react";

export function Help({ summary, children }: { summary: ReactNode; children?: ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <p className="panel-help">
      {summary}
      {children && (
        <>
          {open && <> {children}</>}{" "}
          <button className="help-more" onClick={() => setOpen((o) => !o)}>
            {open ? "Less" : "More…"}
          </button>
        </>
      )}
    </p>
  );
}
