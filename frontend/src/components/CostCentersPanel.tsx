// People & Buildings (cost centers) management — Set up → People & Buildings.
//
// Add / rename / activate the family members (personal) and buildings (business)
// that transactions are attributed to. These are seeded by the setup wizard;
// this panel lets you add or adjust them afterward. Deactivating is a soft-delete
// — existing tags keep their entity, the entity just drops out of the pickers.
// There is no hard delete (a cost center with history should be deactivated).

import { useEffect, useState } from "react";
import { api, type CostCenter } from "../api";
import { ReconciliationStartDate } from "./ReconciliationStartDate";

export function CostCentersPanel() {
  const [items, setItems] = useState<CostCenter[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<number | null>(null);

  async function reload() {
    setItems(await api.listCostCenters()); // sentinels excluded by default
  }
  useEffect(() => {
    reload().catch((e: Error) => setError(e.message));
  }, []);

  async function add(kind: "personal" | "business", name: string) {
    setError(null);
    try {
      await api.createCostCenter(kind, name.trim());
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function rename(id: number, name: string) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchCostCenter(id, { name });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  async function toggleActive(id: number, is_active: boolean) {
    setError(null);
    setSavingId(id);
    try {
      await api.patchCostCenter(id, { is_active });
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSavingId(null);
    }
  }

  if (items === null) {
    return (
      <div className="panel">
        <p className="muted">{error ?? "Loading…"}</p>
      </div>
    );
  }

  const people = items.filter((c) => c.kind === "personal");
  const buildings = items.filter((c) => c.kind === "business");

  return (
    <div className="panel">
      <h2>People &amp; Buildings</h2>
      <p className="panel-help">
        The family members and buildings your transactions are attributed to (cost centers). Add new
        ones here, click a name to rename it, or deactivate ones you no longer use — deactivating
        keeps past transactions tagged to them and only hides them from the pickers (there's no
        delete).
      </p>
      {error && <div className="panel-error">{error}</div>}
      <section className="cc-section">
        <h3>Reconciliation start date</h3>
        <ReconciliationStartDate />
      </section>
      <CCSection
        title="People"
        kind="personal"
        items={people}
        savingId={savingId}
        onAdd={add}
        onRename={rename}
        onToggle={toggleActive}
      />
      <CCSection
        title="Buildings"
        kind="business"
        items={buildings}
        savingId={savingId}
        onAdd={add}
        onRename={rename}
        onToggle={toggleActive}
      />
    </div>
  );
}

function CCSection({
  title,
  kind,
  items,
  savingId,
  onAdd,
  onRename,
  onToggle,
}: {
  title: string;
  kind: "personal" | "business";
  items: CostCenter[];
  savingId: number | null;
  onAdd: (kind: "personal" | "business", name: string) => void;
  onRename: (id: number, name: string) => void;
  onToggle: (id: number, isActive: boolean) => void;
}) {
  const [newName, setNewName] = useState("");
  const noun = kind === "personal" ? "person" : "building";

  function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!newName.trim()) return;
    onAdd(kind, newName);
    setNewName("");
  }

  return (
    <section className="cc-section">
      <h3>{title}</h3>
      <table className="ctable">
        <tbody>
          {items.map((c) => (
            <CCRow key={c.id} cc={c} saving={savingId === c.id} onRename={onRename} onToggle={onToggle} />
          ))}
          {items.length === 0 && (
            <tr>
              <td className="muted">No {title.toLowerCase()} yet.</td>
            </tr>
          )}
        </tbody>
      </table>
      <form className="cc-add" onSubmit={submit}>
        <input
          value={newName}
          onChange={(e) => setNewName(e.target.value)}
          placeholder={`Add a ${noun}…`}
          maxLength={80}
        />
        <button type="submit" disabled={!newName.trim()}>
          Add {noun}
        </button>
      </form>
    </section>
  );
}

function CCRow({
  cc,
  saving,
  onRename,
  onToggle,
}: {
  cc: CostCenter;
  saving: boolean;
  onRename: (id: number, name: string) => void;
  onToggle: (id: number, isActive: boolean) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(cc.name);
  useEffect(() => setName(cc.name), [cc.name]);

  function commit() {
    setEditing(false);
    const trimmed = name.trim();
    if (trimmed && trimmed !== cc.name) onRename(cc.id, trimmed);
    else setName(cc.name);
  }

  return (
    <tr className={cc.is_active ? "" : "cc-inactive"}>
      <td>
        {editing ? (
          <input
            autoFocus
            value={name}
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === "Enter") commit();
              if (e.key === "Escape") {
                setName(cc.name);
                setEditing(false);
              }
            }}
          />
        ) : (
          <button className="cc-name" onClick={() => setEditing(true)} title="Click to rename">
            {cc.name}
          </button>
        )}
        {!cc.is_active && <span className="muted"> · inactive</span>}
      </td>
      <td className="actions">
        <button className="ghost" disabled={saving} onClick={() => onToggle(cc.id, !cc.is_active)}>
          {cc.is_active ? "Deactivate" : "Activate"}
        </button>
      </td>
    </tr>
  );
}
