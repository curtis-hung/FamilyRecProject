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
import { Help } from "./common/Help";
import { api, type Category } from "../api";
import { SortHeader, cycleSort, type SortState } from "./common/TableSort";

type SortKey = "name" | "count" | "status";

// Client-side sort of the non-sentinel categories. null = the saved manual
// (drag) order — the order categories appear in pickers.
function sortRows(rows: Category[], sort: SortState<SortKey>): Category[] {
  if (sort === null) return rows.slice().sort((a, b) => a.sort_order - b.sort_order);
  const dir = sort.dir === "asc" ? 1 : -1;
  const cmp: Record<SortKey, (a: Category, b: Category) => number> = {
    name: (a, b) => a.name.localeCompare(b.name),
    count: (a, b) => a.transaction_count - b.transaction_count,
    status: (a, b) => Number(b.is_active) - Number(a.is_active), // asc = active first
  };
  return rows.slice().sort((a, b) => dir * cmp[sort.key](a, b));
}

export function CategoriesPanel() {
  const [rows, setRows] = useState<Category[] | null>(null);
  const [newName, setNewName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);
  const [reassigningId, setReassigningId] = useState<number | null>(null);
  const [sort, setSort] = useState<SortState<SortKey>>(null); // null = manual (drag) order
  const [search, setSearch] = useState("");
  // Success messages (green) — kept apart from errors, which render red.
  const [notice, setNotice] = useState<string | null>(null);

  // First click sorts (name/status A→Z, tagged most-first), a second reverses, a
  // third returns to the manual drag order.
  function toggleSort(key: SortKey) {
    setSort((cur) => cycleSort(cur, key, key === "count" ? "desc" : "asc"));
  }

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

  async function toggleExclude(id: number, exclude: boolean) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchCategory(id, { exclude_from_totals: exclude });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function remove(row: Category) {
    setError(null);
    const { proceed, cascade } = await confirmCascadeDelete({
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
      setNotice(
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

  const q = search.trim().toLowerCase();
  const searchActive = q !== "";
  const matches = (c: Category) => c.name.toLowerCase().includes(q);
  const nonSentinel = rows.filter((r) => !r.is_sentinel && (!searchActive || matches(r)));
  const displayRows = sortRows(nonSentinel, sort);
  const sentinels = rows.filter((r) => r.is_sentinel && (!searchActive || matches(r)));
  // Reassign targets are the full active set — never filtered by the search.
  const activeTargets = rows.filter((r) => r.is_active);
  // Drag reorder only makes sense over the full list in manual order.
  const dragEnabled = sort === null && !searchActive;

  const renderRow = (c: Category, drag?: DragProps) => (
    <CategoryRow
      key={c.id}
      drag={drag}
      row={c}
      busy={savingId === c.id}
      reassigning={reassigningId === c.id}
      reassignTargets={activeTargets.filter((t) => t.id !== c.id)}
      onRename={(name) => rename(c.id, name)}
      onToggleActive={(active) => toggleActive(c.id, active)}
      onToggleExclude={(exclude) => toggleExclude(c.id, exclude)}
      onDelete={() => remove(c)}
      onStartReassign={() => setReassigningId(c.id)}
      onCancelReassign={() => setReassigningId(null)}
      onReassign={(toId) => reassign(c, toId)}
    />
  );

  return (
    <div className="panel">
      <h2>Categories</h2>
      <Help summary="Click a name to rename, drag to reorder, untick In totals for transfers.">
        <strong>Drag</strong> a row to set the manual order (used in category pickers). Or{" "}
        <strong>search</strong> / click a <strong>column header</strong> to sort — searching or
        sorting pauses drag; hit <strong>Manual order</strong> to re-enable it.{" "}
        <strong>Reassign all</strong> moves every transaction tagged with a category to another —
        useful for emptying the sentinel "Uncategorized", or consolidating before a delete. Untick{" "}
        <strong>In totals</strong> for money that only moves between the family's own accounts (card
        payments, transfers, interest): those rows keep their tags but never count in anyone's
        spending, a building's balance, or a reconciliation.
      </Help>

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
      {notice && (
        <div className="notice-ok" onClick={() => setNotice(null)}>
          ✓ {notice}
        </div>
      )}

      <div className="list-toolbar">
        <input
          type="search"
          className="list-search"
          placeholder="Search categories…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        {!dragEnabled && (
          <button
            className="ghost list-reset"
            onClick={() => {
              setSort(null);
              setSearch("");
            }}
          >
            ↕ Manual order (drag)
          </button>
        )}
      </div>

      <div className="list-scroll">
        <table className="ctable">
          <thead>
            <tr>
              <th></th>
              <SortHeader label="Name" sortKey="name" sort={sort} onSort={toggleSort} />
              <SortHeader label="Tagged" sortKey="count" sort={sort} onSort={toggleSort} className="num" />
              <SortHeader label="Status" sortKey="status" sort={sort} onSort={toggleSort} />
              <th title="Untick for card payments, transfers and interest: never counted in spend or balances">
                In totals
              </th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            {dragEnabled ? (
              <SortableList ids={displayRows.map((r) => r.id)} onReorder={handleReorder}>
                {displayRows.map((c) => (
                  <SortableRow key={c.id} id={c.id}>
                    {(drag) => renderRow(c, drag)}
                  </SortableRow>
                ))}
              </SortableList>
            ) : (
              displayRows.map((c) => renderRow(c))
            )}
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
            {displayRows.length === 0 && sentinels.length === 0 && (
              <tr>
                <td colSpan={6} className="muted">
                  {searchActive ? "No categories match your search." : "No categories yet."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

interface CategoryRowProps {
  drag?: DragProps; // absent when a column sort is active (drag paused)
  row: Category;
  busy: boolean;
  reassigning: boolean;
  reassignTargets: Category[];
  onRename: (name: string) => void;
  onToggleActive: (active: boolean) => void;
  onToggleExclude: (exclude: boolean) => void;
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
    <tr ref={drag?.setNodeRef} style={drag?.style} className={!row.is_active ? "inactive" : undefined}>
      <td className="drag-cell">
        {drag ? (
          <DragHandle {...drag.handleProps} />
        ) : (
          <span className="drag-disabled" title="Sorting is active — use Manual order to drag">
            ↕
          </span>
        )}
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
          <span className="editable" onClick={() => setEditing(true)} title="Click to rename">
            {row.name}
          </span>
        )}
      </td>
      <td className="num">
        {row.transaction_count > 0 ? (
          row.transaction_count
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td className="status">{row.is_active ? "Active" : "Inactive"}</td>
      <td className="in-totals">
        <input
          type="checkbox"
          checked={!row.exclude_from_totals}
          disabled={busy}
          onChange={(e) => props.onToggleExclude(!e.target.checked)}
          aria-label={`Count "${row.name}" in totals`}
          title={row.exclude_from_totals ? "Left out of all totals" : "Counted in totals"}
        />
      </td>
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
      </td>
      <td className="num">
        {row.transaction_count > 0 ? (
          row.transaction_count
        ) : (
          <span className="muted">—</span>
        )}
      </td>
      <td className="status">{row.is_active ? "Active" : "Inactive"}</td>
      <td></td>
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
