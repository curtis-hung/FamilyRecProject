// In-app dialogs and side panels (UI overhaul 2026-10-08).
//
// The browser's own window.confirm / window.prompt look out of place in the dark
// theme, can't hold a form, and are silently auto-cancelled by some embedded
// browsers (the Claude preview pane — and possibly the future Windows app shell),
// which made Delete buttons appear broken. These render inside the page instead.
// Escape or a click on the dimmed backdrop cancels.

import { useEffect, type ReactNode } from "react";

function useEscape(onClose: () => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
}

export function Dialog({
  title,
  onClose,
  children,
  actions,
}: {
  title: string;
  onClose: () => void;
  children?: ReactNode;
  actions: ReactNode;
}) {
  useEscape(onClose);
  return (
    <div className="dialog-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title}>
        <h3 className="dialog-title">{title}</h3>
        {children && <div className="dialog-body">{children}</div>}
        <div className="dialog-actions">{actions}</div>
      </div>
    </div>
  );
}

/** "Are you sure?" with a clearly labelled confirm button. */
export function ConfirmDialog({
  title,
  message,
  confirmLabel = "Confirm",
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: {
  title: string;
  message?: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Dialog
      title={title}
      onClose={onCancel}
      actions={
        <>
          <button className="ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
          <button className={danger ? "btn-danger" : "btn-primary"} onClick={onConfirm} disabled={busy}>
            {busy ? "Working…" : confirmLabel}
          </button>
        </>
      }
    >
      {message}
    </Dialog>
  );
}

/** A panel that slides in from the right over the page (details, drill-downs). */
export function SidePanel({
  title,
  subtitle,
  onClose,
  children,
}: {
  title: string;
  subtitle?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  useEscape(onClose);
  return (
    <div className="sidepanel-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside className="sidepanel" role="dialog" aria-modal="true" aria-label={title}>
        <header className="sidepanel-head">
          <div>
            <h3>{title}</h3>
            {subtitle && <div className="muted">{subtitle}</div>}
          </div>
          <button className="ghost" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </header>
        <div className="sidepanel-body">{children}</div>
      </aside>
    </div>
  );
}
