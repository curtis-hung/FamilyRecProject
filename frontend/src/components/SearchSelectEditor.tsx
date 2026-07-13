// A type-to-filter dropdown cell editor for AG Grid (Community).
//
// AG Grid's built-in `agSelectCellEditor` is a plain dropdown with no typing;
// search-as-you-type is an Enterprise feature (`agRichSelectCellEditor`). This
// custom editor gives the same searchable behavior in Community: a text input
// that filters a known list of options as you type, with arrow-key navigation,
// Enter / click to commit, and Esc to cancel.
//
// It only commits values that exactly match a known option (the grid maps the
// chosen name back to an id), so a typo can't create an invalid tag.

import { useEffect, useMemo, useRef, useState } from "react";
import type { CustomCellEditorProps } from "ag-grid-react";

type Props = CustomCellEditorProps<unknown, string> & { values?: string[] };

export function SearchSelectEditor(props: Props) {
  const values = props.values ?? [];
  const initial = typeof props.value === "string" ? props.value : "";
  const [text, setText] = useState(initial);
  const [highlight, setHighlight] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const filtered = useMemo(() => {
    const q = text.trim().toLowerCase();
    if (!q || q === initial.toLowerCase()) return values;
    return values.filter((v) => v.toLowerCase().includes(q));
  }, [text, values, initial]);

  useEffect(() => {
    inputRef.current?.focus();
    inputRef.current?.select();
  }, []);

  // Keep the highlighted option in view as you arrow through.
  useEffect(() => {
    const el = listRef.current?.children[highlight] as HTMLElement | undefined;
    el?.scrollIntoView({ block: "nearest" });
  }, [highlight]);

  function commit(val: string) {
    props.onValueChange(val);
    props.stopEditing();
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setHighlight((h) => Math.min(h + 1, filtered.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setHighlight((h) => Math.max(h - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      if (filtered[highlight]) commit(filtered[highlight]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      props.stopEditing(true); // cancel — keep the original value
    }
  }

  return (
    <div className="cell-combo">
      <input
        ref={inputRef}
        className="cell-combo-input"
        value={text}
        placeholder="Type to filter…"
        role="combobox"
        aria-expanded
        aria-controls="cell-combo-list"
        aria-autocomplete="list"
        aria-activedescendant={filtered[highlight] ? `cell-combo-opt-${highlight}` : undefined}
        onChange={(e) => {
          setText(e.target.value);
          setHighlight(0);
        }}
        onKeyDown={onKeyDown}
      />
      <ul className="cell-combo-list" id="cell-combo-list" role="listbox" ref={listRef}>
        {filtered.map((v, i) => (
          <li
            key={v}
            id={`cell-combo-opt-${i}`}
            role="option"
            aria-selected={i === highlight}
            className={i === highlight ? "active" : undefined}
            // onMouseDown (not onClick) so we commit before the input's blur fires.
            onMouseDown={(e) => {
              e.preventDefault();
              commit(v);
            }}
            onMouseEnter={() => setHighlight(i)}
          >
            {v}
          </li>
        ))}
        {filtered.length === 0 && <li className="cell-combo-empty">No match</li>}
      </ul>
    </div>
  );
}
