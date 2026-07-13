// A labelled <select> for mapping one normalized field to a CSV/Excel column.
// Shared by the credit-card import (ImportPanel) and the historical Excel
// import (HistoricalPanel), which previously carried byte-identical copies.

export function ColPicker({
  label,
  value,
  headers,
  onChange,
  required,
  allowNone,
}: {
  label: string;
  value: string;
  headers: string[];
  onChange: (v: string) => void;
  required?: boolean;
  allowNone?: boolean;
}) {
  return (
    <label className="mapping-field">
      <span>
        {label} {required && <em className="req">*</em>}
      </span>
      <select value={value} onChange={(e) => onChange(e.target.value)}>
        {(allowNone || !required) && <option value="">—</option>}
        {required && !value && <option value="">Select a column…</option>}
        {headers.map((h) => (
          <option key={h} value={h}>
            {h}
          </option>
        ))}
      </select>
    </label>
  );
}
