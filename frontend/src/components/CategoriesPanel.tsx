// Categories CRUD UI — Settings → Categories.
//
// Capabilities:
// - Add a new category (POST).
// - Rename inline (click name, edit, Enter to commit).
// - Activate / deactivate (PATCH).
// - Drag-and-drop reorder (dnd-kit, sortable handle on the left).
// - **Reassign** all transactions tagged with this category to another category
//   (the "recategorize every blank cell with a press of a button" affordance,
//   available on the sentinel Uncategorized row too).
// - **Delete** with a safety net: blocked when transactions still reference
//   the category, with a cascade-delete option exposed in the confirm flow
//   ("also delete the N transactions"). Sentinels are never deletable.
//
// Keyboard reorder works via dnd-kit's KeyboardSensor: focus the handle,
// Space to grab, arrows to move, Space to drop, Escape to cancel.

import { useEffect, useState } from "react";
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { api, type Category } from "../api";

export function CategoriesPanel() {
  const [rows, setRows] = useState<Category[] | null>(null);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [reassigningId, setReassigningId] = useState<number | null>(null);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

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
    if (row.transaction_count > 0) {
      const yes = window.confirm(
        `Delete "${row.name}" AND its ${row.transaction_count} ` +
          `transaction(s)?\n\n` +
          `Choosing OK deletes the category and every transaction tagged ` +
          `with it. (Deleted transactions can be re-imported from their ` +
          `original CSV; the dedupe slot is freed.)\n\n` +
          `If you'd rather keep the transactions and just delete the ` +
          `category, click Cancel, then use "Reassign all" to move them ` +
          `to another category first.`,
      );
      if (!yes) return;
      setSavingId(row.id);
      try {
        await api.deleteCategory(row.id, { cascade: true });
        await reload();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setSavingId(null);
      }
      return;
    }
    const yes = window.confirm(`Delete "${row.name}"? This can't be undone.`);
    if (!yes) return;
    setSavingId(row.id);
    try {
      await api.deleteCategory(row.id);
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
      // Light feedback for the bulk move; surfaced in the panel-help area
      // is too quiet — we'll use the error banner with a neutral message.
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

  async function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event;
    if (!over || active.id === over.id || !rows) return;

    const nonSentinelOrdered = rows
      .filter((r) => !r.is_sentinel)
      .slice()
      .sort((a, b) => a.sort_order - b.sort_order);
    const oldIdx = nonSentinelOrdered.findIndex((r) => r.id === active.id);
    const newIdx = nonSentinelOrdered.findIndex((r) => r.id === over.id);
    if (oldIdx < 0 || newIdx < 0) return;

    const next = arrayMove(nonSentinelOrdered, oldIdx, newIdx);

    const prev = rows;
    setRows([
      ...next.map((r, i) => ({ ...r, sort_order: (i + 1) * 10 })),
      ...rows.filter((r) => r.is_sentinel),
    ]);

    setError(null);
    try {
      await api.reorderCategories(next.map((r) => r.id));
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

      <DndContext
        sensors={sensors}
        collisionDetection={closestCenter}
        onDragEnd={handleDragEnd}
      >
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
            <SortableContext
              items={nonSentinelOrdered.map((r) => r.id)}
              strategy={verticalListSortingStrategy}
            >
              {nonSentinelOrdered.map((c) => (
                <SortableCategoryRow
                  key={c.id}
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
              ))}
            </SortableContext>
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
      </DndContext>
    </div>
  );
}

interface SortableRowProps {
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

function SortableCategoryRow(props: SortableRowProps) {
  const { row, busy, reassigning } = props;
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } =
    useSortable({ id: row.id });
  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.4 : 1,
  };

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(row.name);

  function commit() {
    if (draft.trim() && draft !== row.name) props.onRename(draft.trim());
    setEditing(false);
  }

  return (
    <tr
      ref={setNodeRef}
      style={style}
      className={!row.is_active ? "inactive" : undefined}
    >
      <td className="drag-cell">
        <button
          type="button"
          className="drag-handle"
          {...attributes}
          {...listeners}
          aria-label="Drag to reorder"
          title="Drag to reorder"
        >
          ⋮⋮
        </button>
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
            <span
              className="editable"
              onClick={() => setEditing(true)}
              title="Click to rename"
            >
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
              <button
                className="ghost"
                disabled={busy}
                onClick={props.onStartReassign}
              >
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
