// CSV import — drag-and-drop upload, column mapping, and dedupe visibility.
//
// Flow (slice 1A.3):
//   1. Pick the card the statement belongs to.
//   2. Drag a CSV in (or click to browse). We read it as text and ask the
//      backend to *preview* it — headers, sample rows, and either a saved
//      column mapping for this layout or the adapter's suggested mapping.
//   3. If this exact header layout was mapped before, we auto-apply that mapping
//      and import. Otherwise we show the column-mapping form pre-filled with the
//      suggestion, and the operator confirms.
//   4. The result is an explicit toast: "Imported X new rows; Y skipped as
//      duplicates." Silent dedupe is unacceptable (docs/architecture.md §2), so
//      when Y > 0 a "View skipped" panel lists every skipped row with a
//      "Force-import as new" button that bypasses the dedupe key for that row.
//
// We keep the file text + chosen mapping in state so "Force-import as new" can
// re-submit without re-reading the file.

import { useEffect, useRef, useState } from "react";
import {
  api,
  fileToBase64,
  formatCents,
  type Account,
  type AmountStyle,
  type Bank,
  type ColumnMapping,
  type ImportPreview,
  type ImportResult,
} from "../api";
import { ImportHistory } from "./ImportHistory";
import { ColPicker } from "./common/ColPicker";
import { askConfirm } from "./common/confirm";
import { FileDropzone } from "./common/FileDropzone";
import { LivePreview, useDebouncedPreview } from "./common/LivePreview";

type Phase =
  | { kind: "idle" }
  | { kind: "previewing" }
  // `initial` pre-fills the form (the mapping being corrected by "Undo & re-map").
  | { kind: "mapping"; preview: ImportPreview; initial?: ColumnMapping }
  | { kind: "importing" }
  | { kind: "result"; result: ImportResult };

export function ImportPanel({
  account,
  onImported,
  hideHistoryAccountId,
}: { account?: Account; onImported?: () => void; hideHistoryAccountId?: number | null } = {}) {
  // When `account` is provided (the central reimbursement account, from the
  // Import tab's bank mode), the panel is pinned to it: no card dropdown, no fetch.
  // `hideHistoryAccountId` keeps that account's statements out of the card mode's history.
  const pinned = account ?? null;
  const [accounts, setAccounts] = useState<Account[] | null>(pinned ? [pinned] : null);
  const [accountId, setAccountId] = useState<number | null>(pinned ? pinned.id : null);
  const [error, setError] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const [historyKey, setHistoryKey] = useState(0);

  // Kept for the force-import re-submit. `content` is CSV text; `contentB64` is
  // set instead when the upload is an .xlsx (the backend converts it to CSV).
  const fileRef = useRef<{ filename: string; content: string; contentB64: string | null } | null>(
    null,
  );
  // The mapping last used to import, reused by the result view's force-import.
  const importMappingRef = useRef<ColumnMapping | null>(null);
  // Every source_file created during this result session (the initial import
  // plus any "force-import as new", which each create a NEW source_file). Undo
  // must delete all of them, else forced rows are orphaned.
  const importedFileIdsRef = useRef<Set<number>>(new Set());
  // The file's preview (headers etc.), kept so "Undo & re-map" can reopen the
  // mapping form after a saved layout was auto-applied.
  const previewRef = useRef<ImportPreview | null>(null);
  // The card this upload was previewed for. Imports always go there, so changing
  // the picker (or adding a card) can never retarget a pending file.
  const uploadAccountRef = useRef<number | null>(null);

  // Issuers for the card picker's labels and the "+ New card" form.
  const [banks, setBanks] = useState<Bank[]>([]);
  const [addingCard, setAddingCard] = useState(false);

  useEffect(() => {
    if (pinned) return; // pinned to a specific account — nothing to fetch
    api
      .listAccounts({ only_active: true })
      .then((a) => {
        setAccounts(a);
        if (a[0]) setAccountId(a[0].id);
      })
      .catch((e: Error) => setError(e.message));
    api
      .listBanks()
      .then(setBanks)
      .catch(() => setBanks([]));
  }, [pinned]);

  const issuerName = (key: string | null) => banks.find((b) => b.key === key)?.display ?? key ?? "";

  // A card created right here (no detour to Accounts) is selected straight away.
  function cardAdded(card: Account) {
    setAccounts((cur) => [...(cur ?? []), card]);
    setAccountId(card.id);
    setAddingCard(false);
  }

  function reset() {
    fileRef.current = null;
    uploadAccountRef.current = null;
    importedFileIdsRef.current = new Set();
    setPhase({ kind: "idle" });
    setError(null);
  }

  // Delete every source_file this result session created (initial + any forced
  // rows). Returns false if nothing was undone (declined, or an error).
  async function deleteSessionImports(title: string, message: string): Promise<boolean> {
    const ids = [...importedFileIdsRef.current];
    const confirmLabel = title.replace(/\?$/, "");
    if (ids.length > 0 && !(await askConfirm({ title, message, confirmLabel }))) return false;
    try {
      for (const id of ids) await api.deleteImport(id);
      importedFileIdsRef.current = new Set();
      setHistoryKey((k) => k + 1);
      onImported?.();
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    }
  }

  async function undoImport() {
    const ok = await deleteSessionImports(
      "Undo this import?",
      "It removes the rows that were just imported (e.g. if you picked the wrong account). " +
        "You can re-import the file afterward.",
    );
    if (ok) reset();
  }

  // Wrong columns or signs on a remembered layout: remove what was just imported
  // and reopen the mapping form pre-filled with the mapping that was used. Saving
  // from there overwrites the remembered mapping for this layout.
  async function undoAndRemap() {
    const preview = previewRef.current;
    const used = importMappingRef.current;
    if (!preview || !used) return;
    const ok = await deleteSessionImports(
      "Undo & re-map?",
      "The rows just imported are removed; you'll re-import with the corrected mapping.",
    );
    if (ok) setPhase({ kind: "mapping", preview, initial: used });
  }

  async function handleFile(file: File) {
    if (accountId == null) {
      setError("Pick a card first.");
      return;
    }
    setError(null);
    // .xlsx is binary → send it as base64 (the backend reads its first sheet and
    // converts to CSV). Everything else is read as text and parsed as CSV.
    const isXlsx = /\.xlsx$/i.test(file.name);
    const content = isXlsx ? "" : await file.text();
    const contentB64 = isXlsx ? await fileToBase64(file) : null;
    fileRef.current = { filename: file.name, content, contentB64 };
    uploadAccountRef.current = accountId;
    setAddingCard(false);
    setPhase({ kind: "previewing" });
    try {
      const preview = await api.previewImport(accountId, file.name, content, contentB64);
      previewRef.current = preview;
      if (preview.saved_mapping) {
        // Known layout → auto-apply and import.
        await doImport(preview.saved_mapping, false);
      } else {
        setPhase({ kind: "mapping", preview });
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "idle" });
    }
  }

  async function doImport(mapping: ColumnMapping, saveMapping: boolean, forceKeys: string[] = []) {
    const target = uploadAccountRef.current;
    if (target == null || !fileRef.current) return;
    importMappingRef.current = mapping;
    setPhase({ kind: "importing" });
    try {
      const result = await api.runImport(target, {
        filename: fileRef.current.filename,
        content: fileRef.current.content,
        content_b64: fileRef.current.contentB64,
        mapping,
        save_mapping: saveMapping,
        force_keys: forceKeys,
      });
      // Fresh import → this is the session's first (and so far only) source_file.
      importedFileIdsRef.current = new Set(
        result.source_file_id != null ? [result.source_file_id] : [],
      );
      setPhase({ kind: "result", result });
      setHistoryKey((k) => k + 1);
      onImported?.();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setPhase({ kind: "idle" });
    }
  }

  async function forceImport(mapping: ColumnMapping, key: string, prior: ImportResult) {
    const target = uploadAccountRef.current;
    if (target == null || !fileRef.current) return;
    try {
      const res = await api.runImport(target, {
        filename: fileRef.current.filename,
        content: fileRef.current.content,
        content_b64: fileRef.current.contentB64,
        mapping,
        save_mapping: false,
        force_keys: [key],
      });
      // Merge: the forced row now landed; drop it from the skipped list and
      // bump the running imported count.
      const merged: ImportResult = {
        ...prior,
        imported: prior.imported + res.imported,
        skipped: prior.skipped - res.imported,
        skipped_rows: prior.skipped_rows.filter((r) => r.dedupe_key !== key),
      };
      // A force-import creates its OWN source_file — track it so Undo removes it too.
      if (res.source_file_id != null) importedFileIdsRef.current.add(res.source_file_id);
      setPhase({ kind: "result", result: merged });
      setHistoryKey((k) => k + 1);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  if (accounts === null) {
    return (
      <div className="panel">
        <p>Loading…</p>
      </div>
    );
  }

  // Need the mapping that produced a result for force-import re-submits. When
  // we're showing a result, recover it from the saved/suggested mapping path:
  // the mapping is whatever we last imported with, captured below.
  return (
    <div className={`panel import-panel ${pinned ? "import-bank" : "import-cards"}`}>
      <h2>{pinned ? "🏦 Reimbursement bank statement" : "💳 Credit-card statements"}</h2>
      <p className="panel-help">
        {pinned ? (
          <>
            Drop the reimbursement account's CSV or Excel (.xlsx) file. Deposits are matched to a
            building by their description and tagged as reimbursements; outstanding balances show in{" "}
            <strong>Dashboards</strong>. The first time you upload a layout, map its columns once.
          </>
        ) : (
          <>
            Drop a credit-card CSV or Excel (.xlsx) file to bring its transactions in. The first time
            you upload a new statement layout, you'll map its columns once; we remember it for that
            card after that. Everything lands flagged red for review — categorizing comes next.
          </>
        )}
      </p>

      {accounts.length === 0 ? (
        <NewCardForm banks={banks} first onCreated={cardAdded} />
      ) : (
        <>
          {pinned ? (
            <div className="import-account">
              <span>Account</span>
              <strong>
                {pinned.display_name}
                {pinned.bank ? ` (${pinned.bank}${pinned.last4 ? ` ••${pinned.last4}` : ""})` : ""}
              </strong>
            </div>
          ) : (
            <>
              <div className="import-card-row">
                <label className="import-account">
                  <span>Card</span>
                  <select
                    value={(phase.kind === "idle" ? accountId : uploadAccountRef.current ?? accountId) ?? ""}
                    onChange={(e) => setAccountId(Number(e.target.value))}
                    // An upload belongs to the card it was read for, through the
                    // result screen and any Undo & re-map: switch cards once it's
                    // done (Done / Cancel).
                    disabled={phase.kind !== "idle"}
                    title={phase.kind !== "idle" ? "Finish or cancel this import to switch cards" : undefined}
                  >
                    {accounts.map((a) => (
                      <option key={a.id} value={a.id}>
                        {`${a.display_name} (${issuerName(a.bank)}${a.last4 ? ` ••${a.last4}` : ""})`}
                      </option>
                    ))}
                  </select>
                </label>
                {!addingCard && phase.kind === "idle" && (
                  <button className="ghost" onClick={() => setAddingCard(true)}>
                    + New card
                  </button>
                )}
              </div>
              {addingCard && phase.kind === "idle" && (
                <NewCardForm banks={banks} onCreated={cardAdded} onCancel={() => setAddingCard(false)} />
              )}
            </>
          )}

          {error && <div className="panel-error">{error}</div>}

          {/* Adding a card and uploading a statement never overlap. */}
          {!addingCard &&
            (phase.kind === "idle" || phase.kind === "previewing" || phase.kind === "importing") && (
            <FileDropzone
              accept=".csv,text/csv,.xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onFile={handleFile}
              label={
                phase.kind === "previewing"
                  ? "Reading file…"
                  : phase.kind === "importing"
                    ? "Importing…"
                    : "Drop a CSV or Excel (.xlsx) file here, or click to browse"
              }
            />
          )}

          {phase.kind === "mapping" && uploadAccountRef.current != null && fileRef.current && (
            <MappingForm
              key={phase.initial ? "remap" : "new"}
              preview={phase.preview}
              initial={phase.initial}
              accountId={uploadAccountRef.current}
              content={fileRef.current.content}
              contentB64={fileRef.current.contentB64}
              onCancel={reset}
              onSubmit={(mapping, save) => doImport(mapping, save)}
            />
          )}

          {phase.kind === "result" && importMappingRef.current && (
            <ResultView
              result={phase.result}
              mapping={importMappingRef.current}
              onForce={(mapping, key) => forceImport(mapping, key, phase.result)}
              onUndo={undoImport}
              onRemap={previewRef.current ? undoAndRemap : undefined}
              onDone={reset}
            />
          )}

          <div className="import-history">
            <h3>Import history</h3>
            {/* When pinned (Reconcile tab → central account), scope the history to
                that account so it lists only statements uploaded here. */}
            <ImportHistory
              refreshKey={historyKey}
              onChanged={onImported}
              accountId={pinned?.id}
              excludeAccountId={pinned ? null : hideHistoryAccountId}
            />
          </div>
        </>
      )}
    </div>
  );
}

// ─── "+ New card" (2026-11-18) ──────────────────────────────────────────────────
//
// Add a card without leaving the Import tab: a name, its issuer (which picks the
// issuer's download layout — app/ingest/templates.py) and, optionally, the last 4
// (lets the import warn when a file's card numbers don't match). Everything else
// about a card stays on the Accounts tab.

function NewCardForm({
  banks,
  first = false,
  onCreated,
  onCancel,
}: {
  banks: Bank[];
  /** No cards exist yet — this is the first one. */
  first?: boolean;
  onCreated: (card: Account) => void;
  onCancel?: () => void;
}) {
  const [name, setName] = useState("");
  const [bank, setBank] = useState("");
  const [last4, setLast4] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Issuers first, A–Z; "Generic / Other" last.
  const issuers = [...banks].sort((a, b) =>
    a.key === "generic" ? 1 : b.key === "generic" ? -1 : a.display.localeCompare(b.display),
  );
  const last4Ok = last4 === "" || /^\d{4}$/.test(last4);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!name.trim() || !bank || !last4Ok) return;
    setBusy(true);
    setError(null);
    try {
      onCreated(await api.createAccount({ display_name: name.trim(), bank, last4: last4 || null }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  }

  return (
    <form className="new-card" onSubmit={save}>
      <div className="new-card-title">{first ? "Add your first card" : "New card"}</div>
      {error && <div className="panel-error">{error}</div>}
      <div className="new-card-fields">
        <label>
          <span>Card name</span>
          <input
            autoFocus
            placeholder="e.g. Chase Sapphire — Mom"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label>
          <span>Issuer</span>
          <select value={bank} onChange={(e) => setBank(e.target.value)}>
            <option value="">Choose the issuer…</option>
            {issuers.map((b) => (
              <option key={b.key} value={b.key}>
                {b.display}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>Last 4 (optional)</span>
          <input
            className="last4"
            inputMode="numeric"
            maxLength={4}
            placeholder="1234"
            value={last4}
            onChange={(e) => setLast4(e.target.value.replace(/\D/g, ""))}
          />
        </label>
      </div>
      {!last4Ok && <div className="panel-error">Last 4 must be exactly 4 digits (or left blank).</div>}
      <p className="muted new-card-help">
        The issuer picks how its downloads are read (columns and which way the amounts go). Not listed?
        Choose <strong>Generic / Other</strong> and map the columns once.
      </p>
      <div className="mapping-actions">
        {onCancel && (
          <button type="button" className="ghost" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
        <button type="submit" disabled={busy || !name.trim() || !bank || !last4Ok}>
          {busy ? "Adding…" : "Add card"}
        </button>
      </div>
    </form>
  );
}

// ─── Column-mapping form ────────────────────────────────────────────────────────

const AMOUNT_STYLES: { value: AmountStyle; label: string }[] = [
  { value: "signed", label: "One column — money out is negative (e.g. -82.34)" },
  { value: "positive_out", label: "One column — money out is positive (charges are 82.34)" },
  { value: "debit_credit", label: "Two columns — Debit (money out) and Credit (money in)" },
];

// Also used by the Accounts tab's "Fix mapping" (RemapPanel), which previews
// against the stored file, always saves, and labels the button differently.
export function MappingForm({
  preview,
  initial,
  accountId,
  content,
  contentB64,
  onCancel,
  onSubmit,
  submitLabel = "Import",
  showSave = true,
}: {
  preview: ImportPreview;
  initial?: ColumnMapping;
  accountId: number;
  content: string;
  contentB64: string | null;
  onCancel: () => void;
  onSubmit: (mapping: ColumnMapping, save: boolean) => void;
  submitLabel?: string;
  showSave?: boolean;
}) {
  const suggestion = initial ?? preview.suggested_mapping;
  const [txDate, setTxDate] = useState(suggestion?.transaction_date ?? "");
  const [postedDate, setPostedDate] = useState(suggestion?.posted_date ?? "");
  const [amountStyle, setAmountStyle] = useState<AmountStyle>(
    suggestion?.amount_style ?? "signed",
  );
  const [amount, setAmount] = useState(suggestion?.amount ?? "");
  const [debit, setDebit] = useState(suggestion?.debit ?? "");
  const [credit, setCredit] = useState(suggestion?.credit ?? "");
  const [description, setDescription] = useState<string[]>(suggestion?.description ?? []);
  const [reference, setReference] = useState(suggestion?.reference ?? "");
  const [notes, setNotes] = useState(suggestion?.notes ?? "");
  const [save, setSave] = useState(true);

  const headers = preview.headers;
  const twoCols = amountStyle === "debit_credit";
  const valid = txDate && (twoCols ? debit && credit : amount) && description.length > 0;

  function buildMapping(): ColumnMapping {
    return {
      transaction_date: txDate,
      posted_date: postedDate || txDate,
      amount_style: amountStyle,
      amount: twoCols ? null : amount,
      debit: twoCols ? debit : null,
      credit: twoCols ? credit : null,
      description,
      reference: reference || null,
      notes: notes || null,
    };
  }

  // Live normalized preview: re-fetch (debounced) whenever a mapping choice
  // changes, but only once the required fields are set.
  const { preview: livePreview, loading } = useDebouncedPreview(
    () => (valid ? api.previewImportRows(accountId, content, contentB64, buildMapping()) : null),
    [txDate, postedDate, amountStyle, amount, debit, credit, description.join("|"), reference, notes],
  );

  // "Use the <issuer> layout": fill every field from the recognised layout.
  function applyMapping(m: ColumnMapping) {
    setTxDate(m.transaction_date ?? "");
    setPostedDate(m.posted_date ?? "");
    setAmountStyle(m.amount_style ?? "signed");
    setAmount(m.amount ?? "");
    setDebit(m.debit ?? "");
    setCredit(m.credit ?? "");
    setDescription(m.description ?? []);
    setReference(m.reference ?? "");
    setNotes(m.notes ?? "");
  }

  function toggleDesc(col: string) {
    setDescription((d) => (d.includes(col) ? d.filter((c) => c !== col) : [...d, col]));
  }

  function submit() {
    if (!valid) return;
    onSubmit(buildMapping(), save);
  }

  return (
    <div className="mapping">
      <p className="panel-help">
        {initial ? "Fix the mapping for this layout" : "New layout for this card"} (
        {preview.bank_display}). Tell us which column is which — we'll remember it next time.
        Check the <strong>Amount style</strong>: in the preview, charges should show red (money
        out) and payments/refunds green (money in). The preview below updates as you map. If the file has a
        per-charge <strong>reference / transaction ID</strong>, map it: it lets two real same-day,
        same-amount charges (e.g. two subway rides) both import while still skipping true
        re-uploads.
      </p>

      <div className="mapping-grid">
        <ColPicker label="Transaction date" required value={txDate} headers={headers} onChange={setTxDate} />
        <ColPicker
          label="Posted date (optional)"
          value={postedDate}
          headers={headers}
          onChange={setPostedDate}
          allowNone
        />
        <label className="mapping-field">
          <span>
            Amount style <em className="req">*</em>
          </span>
          <select
            value={amountStyle}
            onChange={(e) => setAmountStyle(e.target.value as AmountStyle)}
          >
            {AMOUNT_STYLES.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        {twoCols ? (
          <>
            <ColPicker label="Debit (money out)" required value={debit} headers={headers} onChange={setDebit} />
            <ColPicker label="Credit (money in)" required value={credit} headers={headers} onChange={setCredit} />
          </>
        ) : (
          <ColPicker label="Amount" required value={amount} headers={headers} onChange={setAmount} />
        )}
        <ColPicker
          label="Reference / transaction ID (optional)"
          value={reference}
          headers={headers}
          onChange={setReference}
          allowNone
        />
        <ColPicker
          label="Notes (optional)"
          value={notes}
          headers={headers}
          onChange={setNotes}
          allowNone
        />
        <div className="mapping-field">
          <span>
            Description <em className="req">*</em>
          </span>
          <div className="desc-cols">
            {headers.map((h) => (
              <label key={h} className="desc-checkbox">
                <input
                  type="checkbox"
                  checked={description.includes(h)}
                  onChange={() => toggleDesc(h)}
                />
                {h}
              </label>
            ))}
          </div>
        </div>
      </div>

      <LivePreview
        preview={livePreview}
        loading={loading}
        onUseTemplate={() => livePreview?.template_mapping && applyMapping(livePreview.template_mapping)}
      />

      {showSave && (
        <label className="save-mapping">
          <input type="checkbox" checked={save} onChange={(e) => setSave(e.target.checked)} />
          Remember this mapping for this card
        </label>
      )}

      <div className="mapping-actions">
        <button className="ghost" onClick={onCancel}>
          Cancel
        </button>
        <button onClick={submit} disabled={!valid}>
          {submitLabel}
        </button>
      </div>
    </div>
  );
}

// ─── Result view ────────────────────────────────────────────────────────────────

function ResultView({
  result,
  mapping,
  onForce,
  onUndo,
  onRemap,
  onDone,
}: {
  result: ImportResult;
  mapping: ColumnMapping;
  onForce: (mapping: ColumnMapping, key: string) => void;
  onUndo: () => void;
  onRemap?: () => void;
  onDone: () => void;
}) {
  const [showSkipped, setShowSkipped] = useState(false);
  const [showImported, setShowImported] = useState(false);

  return (
    <div className="result">
      <div className="result-toast">
        <strong>
          Imported {result.imported} new row{result.imported === 1 ? "" : "s"}
        </strong>
        ; {result.skipped} skipped as duplicate{result.skipped === 1 ? "" : "s"}
        {result.errors > 0 && <>; {result.errors} unreadable</>}.
        {result.mapping_saved && <span className="muted"> Mapping saved.</span>}
      </div>

      {/* The sign check + the "looks mapped wrong" checks, over the whole file.
          A remembered layout imports without the form, so this is where a
          drifted export or the wrong card gets noticed. */}
      {[
        ...(result.sign_warning ? [{ code: "sign", message: result.sign_warning }] : []),
        ...(result.warnings ?? []),
      ].map((w, i) => (
        <div key={w.code} className="sign-warning">
          ⚠️ {w.message}
          {i === 0 && onRemap && (
            <button className="ghost" onClick={onRemap}>
              Undo &amp; fix the mapping
            </button>
          )}
        </div>
      ))}

      <div className="result-links">
        {result.imported > 0 && (
          <button className="ghost" onClick={() => setShowImported((v) => !v)}>
            {showImported ? "Hide imported" : `View imported (${result.imported})`}
          </button>
        )}
        {result.skipped > 0 && (
          <button className="ghost" onClick={() => setShowSkipped((v) => !v)}>
            {showSkipped ? "Hide skipped" : `View skipped (${result.skipped})`}
          </button>
        )}
        {result.source_file_id != null && result.imported > 0 && (
          <button className="ghost danger" onClick={onUndo}>
            Undo import
          </button>
        )}
        {onRemap && !result.sign_warning && !(result.warnings ?? []).length && (
          <button className="ghost" onClick={onRemap} title="Wrong columns or signs? Undo and fix the mapping">
            Undo &amp; re-map
          </button>
        )}
        <button onClick={onDone}>Import another</button>
      </div>

      {result.errors > 0 && (
        <details className="sample">
          <summary>{result.errors} row(s) couldn't be read</summary>
          <ul className="error-list">
            {result.error_rows.map((e, i) => (
              <li key={i}>
                Line {e.line}: {e.reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      {showImported && (
        <div className="sample-scroll">
          <table className="ctable">
            <thead>
              <tr>
                <th>Posted</th>
                <th>Description</th>
                <th className="amt">Amount</th>
              </tr>
            </thead>
            <tbody>
              {result.imported_preview.map((r, i) => (
                <tr key={i}>
                  <td>{r.posted_date}</td>
                  <td>{r.description_raw}</td>
                  <td className={`amt ${r.amount_cents < 0 ? "neg" : "pos"}`}>
                    {formatCents(r.amount_cents)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {result.imported > result.imported_preview.length && (
            <p className="muted">
              Showing first {result.imported_preview.length} of {result.imported}.
            </p>
          )}
        </div>
      )}

      {showSkipped && (
        <div className="skipped">
          <p className="panel-help">
            These rows already exist for this card (same date, amount, and description), so they
            were skipped. If one is a genuine second charge, force it in.
          </p>
          <div className="sample-scroll">
            <table className="ctable">
              <thead>
                <tr>
                  <th>Posted</th>
                  <th>Description</th>
                  <th className="amt">Amount</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {result.skipped_rows.map((r) => (
                  <tr key={r.dedupe_key}>
                    <td>{r.posted_date}</td>
                    <td>{r.description_raw}</td>
                    <td className={`amt ${r.amount_cents < 0 ? "neg" : "pos"}`}>
                      {formatCents(r.amount_cents)}
                    </td>
                    <td className="actions">
                      <button className="ghost" onClick={() => onForce(mapping, r.dedupe_key)}>
                        Force-import as new
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
