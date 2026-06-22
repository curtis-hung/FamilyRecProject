"""Read an uploaded .xlsx workbook into plain header + row dicts (slice 1B.1).

This is the Excel analogue of `parse_csv` in app/ingest/service.py: it turns a
binary workbook into the same shape the rest of the ingest pipeline already
speaks (a header list + a list of ``{header: cell_string}`` dicts), so the
historical import service can reuse the normalize + categorize machinery.

Design notes:
- We read with ``read_only=True, data_only=True`` so large training workbooks
  stream cheaply and we get *cached cell values*, not formula text. (A workbook
  that was never opened in Excel may have no cached values; the trainer is told
  to open+save it once if a column comes back blank.)
- Every cell is coerced to a string the downstream parsers understand. Dates
  become ISO ``YYYY-MM-DD`` (which `parse_date` accepts); integer-valued floats
  lose the trailing ``.0`` so reference/id columns stay clean.
- Like `parse_csv`, the first row that has any non-empty cell is treated as the
  header row; everything after it is data, padded/truncated to the header width.
  (A spreadsheet with a decorative title row above its real headers has the same
  limitation as a CSV with one — the trainer maps per sheet and can eyeball the
  sample before importing.)
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
from datetime import date, datetime, time
from io import BytesIO

import openpyxl


@dataclass
class SheetData:
    name: str
    headers: list[str]
    sample_rows: list[dict[str, str]]  # first `sample` data rows, for preview
    row_count: int  # number of data rows (excludes the header row)
    rows: list[dict[str, str]] = field(default_factory=list)  # all rows when include_rows=True


class WorkbookError(ValueError):
    """The uploaded bytes are not a readable .xlsx workbook."""


def decode_workbook(content_b64: str) -> bytes:
    """Decode the base64 the frontend sends (Excel is binary, unlike CSV text)."""
    try:
        return base64.b64decode(content_b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise WorkbookError("Upload is not valid base64.") from e


def _cell_to_str(v: object) -> str:
    """Coerce one cell value to a string the downstream parsers accept."""
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat()  # drop any time component; we only date txns
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, time):
        return v.isoformat()
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        # "1234.0" → "1234" so id/reference columns stay clean; "82.34" stays.
        return str(int(v)) if v.is_integer() else repr(v)
    return str(v).strip()


def _dedupe_headers(raw: list[str]) -> list[str]:
    """Make a clean, unique, non-empty header for every column.

    Empty headers become ``Column N`` (1-based); repeats get a ``(2)`` suffix so
    a ``{header: cell}`` dict never silently drops a column.
    """
    seen: dict[str, int] = {}
    out: list[str] = []
    for i, h in enumerate(raw):
        name = h.strip() if h else ""
        if not name:
            name = f"Column {i + 1}"
        if name in seen:
            seen[name] += 1
            name = f"{name} ({seen[name]})"
        else:
            seen[name] = 1
        out.append(name)
    return out


def _row_to_dict(headers: list[str], values: tuple) -> dict[str, str]:
    width = len(headers)
    cells = (list(values) + [None] * width)[:width]
    return {h: _cell_to_str(c) for h, c in zip(headers, cells, strict=True)}


def read_sheets(data: bytes, *, sample: int = 5, include_rows: bool = False) -> list[SheetData]:
    """Parse every worksheet into a `SheetData`.

    With ``include_rows=False`` (preview) we read only the header row plus
    ``sample`` data rows and count the rest — cheap even for huge workbooks.
    With ``include_rows=True`` (import) we materialize every data row.
    """
    try:
        wb = openpyxl.load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception as e:  # openpyxl raises a grab-bag of errors on bad input
        raise WorkbookError("Could not read the workbook. Is it a valid .xlsx file?") from e

    try:
        sheets: list[SheetData] = []
        for ws in wb.worksheets:
            headers: list[str] = []
            sample_rows: list[dict[str, str]] = []
            all_rows: list[dict[str, str]] = []
            row_count = 0
            for values in ws.iter_rows(values_only=True):
                if not headers:
                    if not any(c is not None and str(c).strip() for c in values):
                        continue  # skip leading blank rows before the header
                    headers = _dedupe_headers([_cell_to_str(c) for c in values])
                    continue
                if not any(c is not None and str(c).strip() for c in values):
                    continue  # skip blank data rows
                row_count += 1
                row = _row_to_dict(headers, values)
                if len(sample_rows) < sample:
                    sample_rows.append(row)
                if include_rows:
                    all_rows.append(row)
            sheets.append(
                SheetData(
                    name=ws.title,
                    headers=headers,
                    sample_rows=sample_rows,
                    row_count=row_count,
                    rows=all_rows,
                )
            )
        return sheets
    finally:
        wb.close()
