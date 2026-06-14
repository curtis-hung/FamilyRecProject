// Settings → AI panel (slice 1A.9).
//
// Lets the operator enter / rotate the Anthropic API key, choose the model, and
// toggle "auto-classify with AI at import". The key is write-only — the backend
// returns only whether one is set and a last-4 hint, never the value.

import { useEffect, useState } from "react";
import { api, type AiSettings } from "../api";

export function SettingsPanel({ active = true }: { active?: boolean }) {
  const [s, setS] = useState<AiSettings | null>(null);
  const [keyInput, setKeyInput] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!active) return;
    api.getAiSettings().then(setS).catch((e: Error) => setError(e.message));
  }, [active]);

  async function saveKey() {
    if (!keyInput.trim()) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      setS(await api.setApiKey(keyInput.trim()));
      setKeyInput("");
      setNotice("API key saved. It's stored encrypted in your local database.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function clearKey() {
    if (!window.confirm("Remove the stored Anthropic API key? AI features turn off until you add one again."))
      return;
    setBusy(true);
    setError(null);
    try {
      setS(await api.clearApiKey());
      setNotice("API key removed.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function patch(p: { model?: string; auto_classify?: boolean }) {
    setError(null);
    try {
      setS(await api.patchAiSettings(p));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (s === null) {
    return (
      <div className="panel">
        <p className="muted">{error ?? "Loading…"}</p>
      </div>
    );
  }

  return (
    <div className="panel">
      <h2>AI categorization</h2>
      <p className="panel-help">
        When the rules, learned merchants, location rules, and card default all come up empty for a
        transaction, the app can ask Claude for a category and a personal/business decision. It
        sends only the merchant, a scrubbed description, amount, date, and (if found) the
        city/state — <strong>never</strong> account numbers or family-member names. Which family
        member a charge belongs to is always decided here on your machine, never by the AI.
      </p>

      {notice && <div className="rules-notice" onClick={() => setNotice(null)}>{notice}</div>}
      {error && <div className="panel-error">{error}</div>}

      <div className="settings-block">
        <h3 className="rules-subhead">Anthropic API key</h3>
        <p className="muted">
          {s.key_set ? `A key is set (ending ${s.key_hint}).` : "No key set — AI features are off."}
        </p>
        <div className="rf-row">
          <input
            type="password"
            placeholder={s.key_set ? "Enter a new key to replace it" : "sk-ant-…"}
            value={keyInput}
            onChange={(e) => setKeyInput(e.target.value)}
            style={{ flex: 1, minWidth: 0 }}
          />
          <button onClick={saveKey} disabled={busy || !keyInput.trim()}>
            {busy ? "Saving…" : s.key_set ? "Replace key" : "Save key"}
          </button>
          {s.key_set && (
            <button className="ghost danger" onClick={clearKey} disabled={busy}>
              Remove
            </button>
          )}
        </div>
      </div>

      <div className="settings-block">
        <h3 className="rules-subhead">Model</h3>
        <select value={s.model} onChange={(e) => patch({ model: e.target.value })}>
          {s.models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.label}
            </option>
          ))}
        </select>
      </div>

      <div className="settings-block">
        <h3 className="rules-subhead">Auto-classify at import</h3>
        <label className="rf-check">
          <input
            type="checkbox"
            checked={s.auto_classify}
            disabled={!s.key_set}
            onChange={(e) => patch({ auto_classify: e.target.checked })}
          />
          Automatically ask the AI for any imported transaction that no rule could tag
        </label>
        <p className="muted why-hint">
          Off by default — each AI call costs money. With it off, you can still ask per-row from the
          “Why?” panel’s <strong>Ask AI</strong> button. Re-running rules never calls the AI.
        </p>
      </div>
    </div>
  );
}
