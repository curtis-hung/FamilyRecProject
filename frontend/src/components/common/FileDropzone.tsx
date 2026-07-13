// A drag-and-drop / click / keyboard file picker. Shared by the credit-card
// import (ImportPanel) and the historical Excel import (HistoricalPanel), which
// previously carried verbatim copies (and were mouse-only until recently).

import { useRef, useState, type ReactNode } from "react";

export function FileDropzone({
  accept,
  onFile,
  label,
}: {
  accept: string;
  onFile: (file: File) => void;
  label: ReactNode;
}) {
  const [dragging, setDragging] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);
  const open = () => inputRef.current?.click();

  return (
    <div
      className={dragging ? "dropzone dragging" : "dropzone"}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        const f = e.dataTransfer.files[0];
        if (f) onFile(f);
      }}
      onClick={open}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          open();
        }
      }}
      role="button"
      tabIndex={0}
    >
      <input
        ref={inputRef}
        type="file"
        accept={accept}
        style={{ display: "none" }}
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = ""; // allow re-picking the same file
          if (f) onFile(f);
        }}
      />
      {label}
    </div>
  );
}
