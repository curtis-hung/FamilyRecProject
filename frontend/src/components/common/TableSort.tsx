// Shared table controls: a clickable column header + the click-cycle helper,
// reused by list panels (Categories, learned deposit rules, …). The `.col-sort`
// and `.list-scroll` / `.list-toolbar` / `.list-search` styling lives in
// styles.css so every list behaves and looks identical.

export type SortDir = "asc" | "desc";
export type SortState<K extends string> = { key: K; dir: SortDir } | null;

// Cycle a column on click: first click sorts (in `firstDir`), a second click
// reverses, a third returns to the default (unsorted) order.
export function cycleSort<K extends string>(
  cur: SortState<K>,
  key: K,
  firstDir: SortDir = "asc",
): SortState<K> {
  if (cur?.key === key) return cur.dir === "asc" ? { key, dir: "desc" } : null;
  return { key, dir: firstDir };
}

// A clickable column header: neutral ↕ when inactive, ▲/▼ when it's the sort key.
export function SortHeader<K extends string>({
  label,
  sortKey,
  sort,
  onSort,
  className,
}: {
  label: string;
  sortKey: K;
  sort: SortState<K>;
  onSort: (k: K) => void;
  className?: string;
}) {
  const active = sort?.key === sortKey;
  return (
    <th className={className}>
      <button className={`col-sort${active ? " active" : ""}`} onClick={() => onSort(sortKey)}>
        {label}
        <span className="col-sort-arrow">{active ? (sort!.dir === "asc" ? "▲" : "▼") : "↕"}</span>
      </button>
    </th>
  );
}
