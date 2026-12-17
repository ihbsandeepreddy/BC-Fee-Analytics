"""Read client files into an all-text table and find the header row.

Supported at landing: CSV and delimited TXT (``,`` ``|`` tab ``;``), XLSX/XLSM. Fixed-width
files and legacy XLS are not supported yet and raise :class:`UnsupportedFileError`.

Every value is kept as text exactly as the client system exported it (trimmed of nothing),
so Bronze is a faithful copy. XLSX cells that Excel stores as numbers or dates are rendered
canonically: integers without ``.0``, decimals without exponent, dates as ``YYYY-MM-DD``,
date-times as ``YYYY-MM-DD HH:MM:SS``.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import openpyxl
import pyarrow as pa

from bcfee.dictionary.models import normalise_header

HEADER_SCAN_ROWS = 30
CSV_SUFFIXES = {".csv", ".txt", ".tsv", ".psv", ".dat"}
XLSX_SUFFIXES = {".xlsx", ".xlsm"}


class UnsupportedFileError(ValueError):
    pass


@dataclass
class RawTable:
    """A client file as text: cleaned headers plus an Arrow table of string columns.

    ``table`` has one string column per header plus ``_row_no`` (1-based row in the file).
    """

    headers: list[str]
    table: pa.Table
    header_row: int
    sheet: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def num_rows(self) -> int:
        return self.table.num_rows


def cell_to_text(value: object) -> str | None:
    """Render one spreadsheet cell as text (see module docstring)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        if value.time() == time(0, 0):
            return value.date().isoformat()
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, time):
        return value.strftime("%H:%M:%S")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return format(Decimal(repr(value)), "f")
    return str(value)


def clean_headers(raw: Iterable[object]) -> list[str]:
    """Blank headers become ``column_<n>``; repeated headers get ``_2``, ``_3`` suffixes."""
    out: list[str] = []
    seen: dict[str, int] = {}
    for i, h in enumerate(raw, start=1):
        text = " ".join(str(h).split()) if h is not None else ""
        text = text or f"column_{i}"
        n = seen.get(text.lower(), 0) + 1
        seen[text.lower()] = n
        out.append(text if n == 1 else f"{text}_{n}")
    return out


def find_header_row(rows: list[list[str | None]], known: set[str]) -> int:
    """Index of the header row among the first rows of a file.

    Client reports often put a title, run date or filters above the header. The header is
    the row with the most cells that match a known standard name or alias; if none match,
    the first row with at least two non-blank cells.
    """
    best, best_i = 0, None
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        score = sum(1 for c in row if c and normalise_header(c) in known)
        if score > best:
            best, best_i = score, i
    if best_i is not None:
        return best_i
    for i, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        if sum(1 for c in row if c not in (None, "")) >= 2:
            return i
    return 0


def _to_arrow(headers: list[str], body: list[list[str | None]], first_row_no: int) -> pa.Table:
    width = len(headers)
    cols: list[list[str | None]] = [[] for _ in range(width)]
    row_nos: list[int] = []
    for k, row in enumerate(body):
        if all(c in (None, "") for c in row):
            continue  # drop fully blank rows (spacer rows, trailing Excel rows)
        row_nos.append(first_row_no + k)
        for j in range(width):
            cols[j].append(row[j] if j < len(row) else None)
    arrays = [pa.array(c, type=pa.string()) for c in cols]
    arrays.append(pa.array(row_nos, type=pa.int64()))
    return pa.Table.from_arrays(arrays, names=[*headers, "_row_no"])


def read_xlsx(
    path: Path, known: set[str], sheet: str | None = None, header_row: int | None = None
) -> RawTable:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet is not None:
            ws = wb[sheet]
        else:
            # The first sheet that has any data.
            ws = next(
                (w for w in wb.worksheets if any(True for _ in w.iter_rows(max_row=1))),
                wb.worksheets[0],
            )
        rows = [[cell_to_text(v) for v in r] for r in ws.iter_rows(values_only=True)]
        title = ws.title
    finally:
        wb.close()
    if not rows:
        raise UnsupportedFileError(f"{path.name}: sheet {title!r} is empty")
    h = header_row - 1 if header_row else find_header_row(rows, known)
    headers = clean_headers(rows[h])
    # Trim trailing all-blank columns that Excel reports as used.
    while (
        headers
        and headers[-1].startswith("column_")
        and all(len(r) < len(headers) or r[len(headers) - 1] in (None, "") for r in rows[h + 1 :])
    ):
        headers.pop()
    table = _to_arrow(headers, rows[h + 1 :], first_row_no=h + 2)
    return RawTable(headers=headers, table=table, header_row=h + 1, sheet=title)


def _sniff(path: Path) -> tuple[str, str]:
    raw = path.open("rb").read(65536)
    try:
        text = raw.decode("utf-8-sig")
        encoding = "utf-8"
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
        encoding = "latin-1"
    if path.suffix.lower() == ".tsv":
        return "\t", encoding
    # The delimiter is the candidate that appears most often across the first lines.
    lines = [ln for ln in text.splitlines()[:HEADER_SCAN_ROWS] if ln.strip()]
    counts = {d: sum(ln.count(d) for ln in lines) for d in (",", "|", "\t", ";")}
    delim = max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","
    return delim, encoding


def read_delimited(path: Path, known: set[str], header_row: int | None = None) -> RawTable:
    """Read a delimited text file with Python's csv module.

    ``_row_no`` is the physical line number where the record starts, so it stays exact when
    the file has blank lines or quoted line breaks. Rows are converted to Arrow in batches to
    keep memory bounded on large files.
    """
    delim, encoding = _sniff(path)
    with path.open("r", encoding="utf-8-sig" if encoding == "utf-8" else encoding, newline="") as f:
        reader = csv.reader(f, delimiter=delim)
        head: list[tuple[int, list[str]]] = []
        line = 1
        for rec in reader:
            head.append((line, rec))
            line = reader.line_num + 1
            if len(head) >= HEADER_SCAN_ROWS:
                break
        if not head:
            raise UnsupportedFileError(f"{path.name}: file is empty")
        h = (
            header_row - 1
            if header_row
            else find_header_row([[c or None for c in rec] for _, rec in head], known)
        )
        # header_row counts records, not physical lines; report the physical line.
        header_line, header_rec = head[h]
        headers = clean_headers(c or None for c in header_rec)
        width = len(headers)
        batches: list[pa.Table] = []
        buf: list[tuple[int, list[str]]] = list(head[h + 1 :])

        def flush() -> None:
            rows = [(n, r) for n, r in buf if any(c.strip() for c in r)]
            cols = [[(r[j] if j < len(r) else None) for _, r in rows] for j in range(width)]
            arrays = [pa.array(c, type=pa.string()) for c in cols]
            arrays.append(pa.array([n for n, _ in rows], type=pa.int64()))
            batches.append(pa.Table.from_arrays(arrays, names=[*headers, "_row_no"]))
            buf.clear()

        for rec in reader:
            buf.append((line, rec))
            line = reader.line_num + 1
            if len(buf) >= 100_000:
                flush()
        flush()
    table = pa.concat_tables(batches)
    return RawTable(headers=headers, table=table, header_row=header_line)


def read_file(
    path: str | Path, known: set[str], sheet: str | None = None, header_row: int | None = None
) -> RawTable:
    """Read any supported client file. ``known`` is the set of normalised aliases used to
    find the header row (``Dictionary.alias_index`` keys)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in XLSX_SUFFIXES:
        return read_xlsx(path, known, sheet=sheet, header_row=header_row)
    if suffix in CSV_SUFFIXES:
        return read_delimited(path, known, header_row=header_row)
    raise UnsupportedFileError(
        f"{path.name}: {suffix or 'no extension'} is not supported "
        "(use CSV, TXT or XLSX; fixed-width and .xls are not supported yet)"
    )
