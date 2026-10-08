// App-wide "are you sure?" (UI overhaul 2026-10-08) — the in-app replacement for
// window.confirm. Call `await askConfirm({...})` anywhere; it resolves true when
// the operator clicks the confirm button, false on Cancel / Escape / backdrop.
// <ConfirmHost/> is mounted once at the app root and renders the dialog.
//
// Why not window.confirm: it's silently auto-cancelled by some embedded browsers
// (the Claude preview pane; possibly the Windows app shell), which made Delete
// buttons look broken, and it can't match the theme or label its buttons.

import { useEffect, useState, type ReactNode } from "react";
import { ConfirmDialog } from "./Dialog";

export interface ConfirmOptions {
  title: string;
  message?: ReactNode;
  confirmLabel?: string;
  danger?: boolean;
}

type Pending = ConfirmOptions & { resolve: (ok: boolean) => void };

let show: ((p: Pending) => void) | null = null;

export function askConfirm(opts: ConfirmOptions): Promise<boolean> {
  // No host mounted (shouldn't happen) → fall back to the browser's own dialog.
  if (!show) return Promise.resolve(window.confirm(opts.title));
  const open = show;
  return new Promise((resolve) => open({ ...opts, resolve }));
}

export function ConfirmHost() {
  const [pending, setPending] = useState<Pending | null>(null);
  useEffect(() => {
    show = (p) =>
      setPending((cur) => {
        cur?.resolve(false); // a newer question replaces an unanswered one
        return p;
      });
    return () => {
      show = null;
    };
  }, []);
  if (!pending) return null;
  const finish = (ok: boolean) => {
    pending.resolve(ok);
    setPending(null);
  };
  return (
    <ConfirmDialog
      title={pending.title}
      message={pending.message}
      confirmLabel={pending.confirmLabel}
      danger={pending.danger}
      onConfirm={() => finish(true)}
      onCancel={() => finish(false)}
    />
  );
}
