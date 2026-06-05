// Shared delete-confirmation helper, used by every list panel so the
// "delete vs cascade-delete" decision reads the same everywhere.
//
// When `count > 0`, the item still has dependent children (transactions), so we
// confirm a cascade delete with explicit language about what gets removed and
// return `cascade: true`. Otherwise a plain confirm, `cascade: false`.

export interface ConfirmDeleteOptions {
  /** The item's display name, e.g. a category or card name. */
  name: string;
  /** How many dependent children reference it (0 = safe to delete plainly). */
  count: number;
  /** Singular noun for a child, e.g. "transaction". */
  childNoun: string;
  /** Optional extra line shown when count > 0 (e.g. "Deactivate instead to keep history."). */
  altNote?: string;
}

export interface ConfirmDeleteResult {
  proceed: boolean;
  cascade: boolean;
}

export function confirmCascadeDelete(opts: ConfirmDeleteOptions): ConfirmDeleteResult {
  const { name, count, childNoun, altNote } = opts;
  if (count > 0) {
    const noun = count === 1 ? childNoun : `${childNoun}s`;
    const yes = window.confirm(
      `Delete "${name}" AND its ${count} ${noun}?\n\n` +
        `Choosing OK deletes it and every ${childNoun} tied to it. ` +
        `(Deleted transactions can be re-imported from their original CSV; the dedupe slot is freed.)` +
        (altNote ? `\n\n${altNote}` : ""),
    );
    return { proceed: yes, cascade: true };
  }
  const yes = window.confirm(`Delete "${name}"? This can't be undone.`);
  return { proceed: yes, cascade: false };
}
