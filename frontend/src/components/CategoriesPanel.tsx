// Categories CRUD UI — Settings → Categories.
//
// Capabilities: add, inline rename, activate/deactivate, drag-and-drop reorder,
// bulk reassign of tagged transactions, and delete (with cascade when the
// category still has transactions). Sentinels are never reorderable/deletable.
//
// Drag-and-drop and the delete confirm come from the shared primitives in
// components/common/ so every list panel behaves identically.

import { useEffect, useState } from "react";
import { SortableList, SortableRow, DragHandle, type DragProps } from "./common/SortableList";
import { confirmCascadeDelete } from "./common/confirmDelete";
import { api, type Category } from "../api";

export function CategoriesPanel() {
  const [rows, setRows] = useState<Category[] | null>(null);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [reassigningId, setReassigningId] = useState<number | null>(null);

  async function reload() {
    setRows(await api.listCategories({ include_sentinels: true }));
  }

  useEffect(() => {
    reload().catch((e: Error) => setError(e.message));
  }, []);

  async function addCategory(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!newName.trim()) return;
    try {
      await api.createCategory(newName.trim());
      setNewName("");
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function rename(id: number, name: string) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchCategory(id, { name });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function toggleActive(id: number, active: boolean) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchCategory(id, { is_active: active });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function remove(row: Category) {
    setError(null);
    const { proceed, cascade } = confirmCascadeDelete({
      name: row.name,
      count: row.transaction_count,
      childNoun: "transaction",
      altNote: 'To keep the transactions, click Cancel, then use "Reassign all" to move them first.',
    });
    if (!proceed) return;
    setSavingId(row.id);
    try {
      await api.deleteCategory(row.id, { cascade });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function reassign(fromRow: Category, toId: number) {
    setError(null);
    setSavingId(fromRow.id);
    try {
      const res = await api.reassignTransactions(fromRow.id, toId);
      setReassigningId(null);
      await reload();
      const target = (rows ?? []).find((r) => r.id === toId);
      setError(
        `Moved ${res.moved} transaction(s) from "${fromRow.name}" to "${target?.name ?? "selected category"}".`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function handleReorder(newIds: number[]) {
    if (!rows) return;
    const prev = rows;
    const byId = new Map(rows.map((r) => [r.id, r]));
    const reordered = newIds.map((id, i) => ({ ...byId.get(id)!, sort_order: (i + 1) * 10 }));
    setRows([...reordered, ...rows.filter((r) => r.is_sentinel)]);
    setError(null);
    try {
      await api.reorderCategories(newIds);
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      setRows(prev);
    }
  }

  if (rows === null) {
    return (
      <div className="panel">
        <p>Loading…</p>
      </div>
    );
  }

  const nonSentinelOrdered = rows
    .filter((r) => !r.is_sentinel)
    .slice()
    .sort((a, b) => a.sort_order - b.sort_order);
  const sentinels = rows.filter((r) => r.is_sentinel);
  const activeTargets = rows.filter((r) => r.is_active);

  return (
    <div className="panel">
      <h2>Categories</h2>
      <p className="panel-help">
        Drag a row to reorder. Click a name to rename. <strong>Reassign all</strong> moves
        every transaction tagged with this category to another one — useful for emptying
        the sentinel "Uncategorized" in bulk, or for consolidating an old category before
        deleting it. <strong>Delete</strong> on a category with transactions will offer
        to also delete those transactions; otherwise pick "Reassign all" first.
      </p>

      <form className="add-form" onSubmit={addCategory}>
        <input
          placeholder="Add a category…"
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
        />
        <button type="submit" disabled={!newName.trim()}>
          Add
        </button>
      </form>

      {error && <div className="panel-error">{error}</div>}

      <table className="ctable">
        <thead>
          <tr>
            <th></th>
            <th>Name</th>
            <th>Status</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <SortableList ids={nonSentinelOrdered.map((r) => r.id)} onReorder={handleReorder}>
            {nonSentinelOrdered.map((c) => (
              <SortableRow key={c.id} id={c.id}>
                {(drag) => (
                  <CategoryRow
                    drag={drag}
                    row={c}
                    busy={savingId === c.id}
                    reassigning={reassigningId === c.id}
                    reassignTargets={activeTargets.filter((t) => t.id !== c.id)}
                    onRename={(name) => rename(c.id, name)}
                    onToggleActive={(active) => toggleActive(c.id, active)}
                    onDelete={() => remove(c)}
                    onStartReassign={() => setReassigningId(c.id)}
                    onCancelReassign={() => setReassigningId(null)}
                    onReassign={(toId) => reassign(c, toId)}
                  />
                )}
              </SortableRow>
            ))}
          </SortableList>
          {sentinels.map((c) => (
            <SentinelRow
              key={c.id}
              row={c}
              busy={savingId === c.id}
              reassigning={reassigningId === c.id}
              reassignTargets={activeTargets.filter((t) => t.id !== c.id)}
              onStartReassign={() => setReassigningId(c.id)}
              onCancelReassign={() => setReassigningId(null)}
              onReassign={(toId) => reassign(c, toId)}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface CategoryRowProps {
  drag: DragProps;
  row: Category;
  busy: boolean;
  reassigning: boolean;
  reassignTargets: Category[];
  onRename: (name: string) => void;
  onToggleActive: (active: boolean) => void;
  onDelete: () => void;
  onStartReassign: () => void;
  onCancelReassign: () => void;
  onReassign: (toId: number) => void;
}

function CategoryRow(props: CategoryRowProps) {
  const { drag, row, busy, reassigning } = props;
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(row.name);

  function commit() {
    if (draft.trim() && draft !== row.name) props.onRename(draft.trim());
    setEditing(false);
  }

  return (
    <tr ref={drag.setNodeRef} style={drag.style} className={!row.is_active ? "inactive" : undefined}>
      <td className="drag-cell">
        <DragHandle {...drag.handleProps} />
      </td>
      <td>
        {editing ? (
          <input
            autoFocus
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === "Enter") commit();
              if (e.key === "Escape") {
                setDraft(row.name);
                setEditing(false);
              }
            }}
          />
        ) : (
          <>
            <span className="editable" onClick={() => setEditing(true)} title="Click to rename">
              {row.name}
            </span>
            {row.transaction_count > 0 && (
              <em className="count-badge"> {row.transaction_count} tagged</em>
            )}
          </>
        )}
      </td>
      <td className="status">{row.is_active ? "Active" : "Inactive"}</td>
      <td className="actions">
        {reassigning ? (
          <ReassignBar
            targets={props.reassignTargets}
            onCancel={props.onCancelReassign}
            onConfirm={props.onReassign}
            disabled={busy}
          />
        ) : (
          <>
            {row.transaction_count > 0 && (
              <button className="ghost" disabled={busy} onClick={props.onStartReassign}>
                Reassign all
              </button>
            )}
            <button
              className="ghost"
              disabled={busy}
              onClick={() => props.onToggleActive(!row.is_active)}
            >
              {row.is_active ? "Deactivate" : "Activate"}
            </button>
            <button
              className="ghost danger"
              disabled={busy}
              onClick={props.onDelete}
              title={
                row.transaction_count > 0
                  ? "Will offer to also delete the tagged transactions"
                  : "Delete permanently"
              }
            >
              Delete
            </button>
          </>
        )}
      </td>
    </tr>
  );
}

function SentinelRow({
  row,
  busy,
  reassigning,
  reassignTargets,
  onStartReassign,
  onCancelReassign,
  onReassign,
}: {
  row: Category;
  busy: boolean;
  reassigning: boolean;
  reassignTargets: Category[];
  onStartReassign: () => void;
  onCancelReassign: () => void;
  onReassign: (toId: number) => void;
}) {
  return (
    <tr className="sentinel-row">
      <td></td>
      <td>
        <span className="muted">{row.name}</span>
        <em className="badge"> sentinel</em>
        {row.transaction_count > 0 && (
          <em className="count-badge"> {row.transaction_count} tagged</em>
        )}
      </td>
      <td className="status">{row.is_active ? "Active" : "Inactive"}</td>
      <td className="actions">
        {reassigning ? (
          <ReassignBar
            targets={reassignTargets}
            onCancel={onCancelReassign}
            onConfirm={onReassign}
            disabled={busy}
          />
        ) : row.transaction_count > 0 ? (
          <button className="ghost" disabled={busy} onClick={onStartReassign}>
            Reassign all
          </button>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
    </tr>
  );
}

function ReassignBar({
  targets,
  onCancel,
  onConfirm,
  disabled,
}: {
  targets: Category[];
  onCancel: () => void;
  onConfirm: (toId: number) => void;
  disabled: boolean;
}) {
  const [toId, setToId] = useState<number | null>(null);
  return (
    <div className="reassign-bar">
      <select
        value={toId ?? ""}
        onChange={(e) => setToId(e.target.value ? Number(e.target.value) : null)}
        disabled={disabled}
      >
        <option value="">Move to…</option>
        {targets.map((t) => (
          <option key={t.id} value={t.id}>
            {t.name}
          </option>
        ))}
      </select>
      <button
        type="button"
        className="ghost"
        disabled={disabled || toId === null}
        onClick={() => toId !== null && onConfirm(toId)}
      >
        Move
      </button>
      <button type="button" className="ghost" onClick={onCancel} disabled={disabled}>
        Cancel
      </button>
    </div>
  );
}
