// Accounts (credit cards) management — Settings → Accounts.
//
// Add a card, edit its name / bank / last 4 / default cost center inline, drag
// to reorder, activate/deactivate, and delete (cascade-aware when the card has
// transactions). Drag-and-drop and the delete confirm come from the shared
// primitives in components/common/, so this panel behaves exactly like
// Categories and any future list.

import { useEffect, useState } from "react";
import { SortableList, SortableRow, DragHandle, type DragProps } from "./common/SortableList";
import { confirmCascadeDelete } from "./common/confirmDelete";
import { api, type Account, type Bank, type CostCenter } from "../api";

export function AccountsPanel() {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [banks, setBanks] = useState<Bank[]>([]);
  const [costCenters, setCostCenters] = useState<CostCenter[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);

  // Add-form state.
  const [name, setName] = useState("");
  const [bank, setBank] = useState("");
  const [last4, setLast4] = useState("");
  const [defaultCc, setDefaultCc] = useState("");

  async function reload() {
    const [accts, ccs] = await Promise.all([
      api.listAccounts(),
      api.listCostCenters({ only_active: true }),
    ]);
    setAccounts(accts);
    setCostCenters(ccs);
  }

  useEffect(() => {
    api
      .listBanks()
      .then((bs) => {
        setBanks(bs);
        if (bs[0]) setBank(bs[0].key);
      })
      .catch((e: Error) => setError(e.message));
    reload().catch((e: Error) => setError(e.message));
  }, []);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!name.trim() || !bank) return;
    if (last4 && !/^\d{4}$/.test(last4)) {
      setError("Last 4 must be exactly 4 digits (or left blank).");
      return;
    }
    try {
      await api.createAccount({
        display_name: name.trim(),
        bank,
        last4: last4 || null,
        default_cost_center_id: defaultCc ? Number(defaultCc) : null,
      });
      setName("");
      setLast4("");
      setDefaultCc("");
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function patch(id: number, p: Parameters<typeof api.patchAccount>[1]) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchAccount(id, p);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function remove(a: Account) {
    setError(null);
    const { proceed, cascade } = confirmCascadeDelete({
      name: a.display_name,
      count: a.transaction_count,
      childNoun: "transaction",
      altNote: "To keep its history, click Cancel and Deactivate the card instead.",
    });
    if (!proceed) return;
    setSavingId(a.id);
    try {
      await api.deleteAccount(a.id, { cascade });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function handleReorder(newIds: number[]) {
    if (!accounts) return;
    const prev = accounts;
    const byId = new Map(accounts.map((a) => [a.id, a]));
    setAccounts(newIds.map((id, i) => ({ ...byId.get(id)!, sort_order: (i + 1) * 10 })));
    setError(null);
    try {
      await api.reorderAccounts(newIds);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setAccounts(prev);
    }
  }

  if (accounts === null) {
    return (
      <div className="panel">
        <p>Loading…</p>
      </div>
    );
  }

  const ordered = accounts.slice().sort((a, b) => a.sort_order - b.sort_order);

  return (
    <div className="panel accounts-panel">
      <h2>Accounts</h2>
      <p className="panel-help">
        Add each credit card you'll upload statements for. The <strong>bank</strong> selects
        how we parse that card's CSV. <strong>Last 4</strong> helps spot the same card across
        files. The optional <strong>default cost center</strong> is a gentle hint for whose
        spend this card usually is — never a hard rule. Drag a row to reorder; click a name or
        the last 4 to edit.
      </p>

      {banks.length === 0 && (
        <div className="panel-error">
          No ingestion banks are registered, so cards can't be added yet.
        </div>
      )}

      <form className="account-form" onSubmit={add}>
        <input
          placeholder="Card name (e.g. BofA Travel — Mom)"
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
        <select value={bank} onChange={(e) => setBank(e.target.value)}>
          {banks.map((b) => (
            <option key={b.key} value={b.key}>
              {b.display}
            </option>
          ))}
        </select>
        <input
          className="last4"
          placeholder="Last 4"
          inputMode="numeric"
          maxLength={4}
          value={last4}
          onChange={(e) => setLast4(e.target.value.replace(/\D/g, ""))}
        />
        <select value={defaultCc} onChange={(e) => setDefaultCc(e.target.value)}>
          <option value="">No default cost center</option>
          {costCenters.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
        <button type="submit" disabled={!name.trim() || !bank}>
          Add card
        </button>
      </form>

      {error && <div className="panel-error">{error}</div>}

      {accounts.length === 0 ? (
        <p className="muted">No cards yet. Add one above, then head to Import.</p>
      ) : (
        <table className="ctable">
          <thead>
            <tr>
              <th></th>
              <th>Card</th>
              <th>Bank</th>
              <th>Last 4</th>
              <th>Default cost center</th>
              <th>Txns</th>
              <th>Status</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <SortableList ids={ordered.map((a) => a.id)} onReorder={handleReorder}>
              {ordered.map((a) => (
                <SortableRow key={a.id} id={a.id}>
                  {(drag) => (
                    <AccountRow
                      drag={drag}
                      row={a}
                      banks={banks}
                      costCenters={costCenters}
                      busy={savingId === a.id}
                      onPatch={(p) => patch(a.id, p)}
                      onDelete={() => remove(a)}
                    />
                  )}
                </SortableRow>
              ))}
            </SortableList>
          </tbody>
        </table>
      )}
    </div>
  );
}

function AccountRow({
  drag,
  row,
  banks,
  costCenters,
  busy,
  onPatch,
  onDelete,
}: {
  drag: DragProps;
  row: Account;
  banks: Bank[];
  costCenters: CostCenter[];
  busy: boolean;
  onPatch: (p: Parameters<typeof api.patchAccount>[1]) => void;
  onDelete: () => void;
}) {
  const [editingName, setEditingName] = useState(false);
  const [nameDraft, setNameDraft] = useState(row.display_name);
  const [editingLast4, setEditingLast4] = useState(false);
  const [last4Draft, setLast4Draft] = useState(row.last4 ?? "");

  function commitName() {
    if (nameDraft.trim() && nameDraft.trim() !== row.display_name) {
      onPatch({ display_name: nameDraft.trim() });
    }
    setEditingName(false);
  }
  function commitLast4() {
    const v = last4Draft.trim();
    if (v !== (row.last4 ?? "") && (v === "" || /^\d{4}$/.test(v))) {
      onPatch({ last4: v || null });
    }
    setEditingLast4(false);
  }

  return (
    <tr ref={drag.setNodeRef} style={drag.style} className={!row.is_active ? "inactive" : undefined}>
      <td className="drag-cell">
        <DragHandle {...drag.handleProps} />
      </td>
      <td>
        {editingName ? (
          <input
            autoFocus
            value={nameDraft}
            onChange={(e) => setNameDraft(e.target.value)}
            onBlur={commitName}
            onKeyDown={(e) => {
              if (e.key === "Enter") commitName();
              if (e.key === "Escape") {
                setNameDraft(row.display_name);
                setEditingName(false);
              }
            }}
          />
        ) : (
          <span className="editable" onClick={() => setEditingName(true)} title="Click to rename">
            {row.display_name}
          </span>
        )}
      </td>
      <td>
        <select
          value={row.bank ?? ""}
          disabled={busy}
          onChange={(e) => onPatch({ bank: e.target.value })}
        >
          {banks.map((b) => (
            <option key={b.key} value={b.key}>
              {b.display}
            </option>
          ))}
        </select>
      </td>
      <td>
        {editingLast4 ? (
          <input
            autoFocus
            className="last4"
            inputMode="numeric"
            maxLength={4}
            value={last4Draft}
            onChange={(e) => setLast4Draft(e.target.value.replace(/\D/g, ""))}
            onBlur={commitLast4}
            onKeyDown={(e) => {
              if (e.key === "Enter") commitLast4();
              if (e.key === "Escape") {
                setLast4Draft(row.last4 ?? "");
                setEditingLast4(false);
              }
            }}
          />
        ) : (
          <span className="editable" onClick={() => setEditingLast4(true)} title="Click to edit">
            {row.last4 ?? "—"}
          </span>
        )}
      </td>
      <td>
        <select
          value={row.default_cost_center_id ?? ""}
          disabled={busy}
          onChange={(e) =>
            onPatch({
              default_cost_center_id: e.target.value ? Number(e.target.value) : null,
            })
          }
        >
          <option value="">—</option>
          {costCenters.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>
      </td>
      <td>{row.transaction_count}</td>
      <td className="status">{row.is_active ? "Active" : "Inactive"}</td>
      <td className="actions">
        <button className="ghost" disabled={busy} onClick={() => onPatch({ is_active: !row.is_active })}>
          {row.is_active ? "Deactivate" : "Activate"}
        </button>
        <button
          className="ghost danger"
          disabled={busy}
          onClick={onDelete}
          title={
            row.transaction_count > 0
              ? "Will offer to also delete this card's transactions"
              : "Delete permanently"
          }
        >
          Delete
        </button>
      </td>
    </tr>
  );
}
