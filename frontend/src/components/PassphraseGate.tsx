// PassphraseGate — the first thing the operator sees.
//
// Polls /api/auth/status on mount. If the DB is locked, prompts for a
// passphrase; on success, swaps in the wrapped children. If the DB doesn't
// exist yet, the prompt switches to a "set a new passphrase" flow with
// confirmation (slice 1.1's stand-in for the §13.3 first-launch wizard).

import { useEffect, useState, type ReactNode } from "react";
import { api, type AuthStatus } from "../api";

interface Props {
  children: ReactNode;
}

export function PassphraseGate({ children }: Props) {
  const [status, setStatus] = useState<AuthStatus | null>(null);
  const [passphrase, setPassphrase] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api
      .authStatus()
      .then(setStatus)
      .catch((e: Error) =>
        setError(`Can't reach backend: ${e.message}. Is it running on :8000?`),
      );
  }, []);

  // If any request reports the DB locked mid-session (backend restarted / dev
  // --reload dropped the in-memory passphrase), re-check status so this gate
  // re-prompts for the passphrase instead of leaving a raw 423 in some panel.
  useEffect(() => {
    function onLocked() {
      api.authStatus().then(setStatus).catch(() => {});
    }
    window.addEventListener("recon:db-locked", onLocked);
    return () => window.removeEventListener("recon:db-locked", onLocked);
  }, []);

  if (error && !status) {
    return <ErrorScreen message={error} />;
  }

  if (status === null) {
    return <LoadingScreen />;
  }

  if (!status.locked) {
    return <>{children}</>;
  }

  const isCreating = !status.db_exists;

  async function handleSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (isCreating && passphrase !== confirm) {
      setError("Passphrases don't match.");
      return;
    }
    if (passphrase.length < 4) {
      setError("Passphrase must be at least 4 characters.");
      return;
    }
    setSubmitting(true);
    try {
      await api.unlock(passphrase);
      const next = await api.authStatus();
      setStatus(next);
      setPassphrase("");
      setConfirm("");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="gate">
      <form className="gate-card" onSubmit={handleSubmit}>
        <h1>{isCreating ? "Set a passphrase" : "Unlock"}</h1>
        <p className="gate-help">
          {isCreating
            ? "No database exists yet. Choose a passphrase to encrypt one. Don't forget it — there's no recovery."
            : "Enter the passphrase you set when the database was created."}
        </p>
        <label>
          <span>Passphrase</span>
          <input
            type="password"
            autoFocus
            value={passphrase}
            onChange={(e) => setPassphrase(e.target.value)}
            disabled={submitting}
          />
        </label>
        {isCreating && (
          <label>
            <span>Confirm</span>
            <input
              type="password"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
              disabled={submitting}
            />
          </label>
        )}
        {error && <div className="gate-error">{error}</div>}
        <button type="submit" disabled={submitting}>
          {submitting ? "..." : isCreating ? "Create database" : "Unlock"}
        </button>
      </form>
    </div>
  );
}

function LoadingScreen() {
  return (
    <div className="gate">
      <div className="gate-card">
        <p>Connecting to backend…</p>
      </div>
    </div>
  );
}

function ErrorScreen({ message }: { message: string }) {
  return (
    <div className="gate">
      <div className="gate-card">
        <h1>Backend unreachable</h1>
        <p className="gate-error">{message}</p>
      </div>
    </div>
  );
}
