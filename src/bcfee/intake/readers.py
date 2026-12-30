"""Read client files into an all-text table and find the header row.

Supported at landing: CSV and delimited TXT (``,`` ``|`` tab ``;``), XLSX/XLSM. Fixed-width
files and legacy XLS are not supported yet and raise :class:`UnsupportedFileError`.

Every value is kept as text exactly as the client system exported it (trimmed of nothing),
so Bronze is a faithful copy. XLSX cells that Excel stores as numbers or dates are rendered
canonically: integers without ``.0``, decimals without exponent, dates as ``YYYY-MM-DD``,
date-times as ``YYYY-MM-DD HH:MM:SS``.
"""

from __future__ import annotations

import codecs
import csv
import io
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import openpyxl
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
from openpyxl.utils.exceptions import InvalidFileException

from bcfee.dictionary.models import normalise_header
from bcfee.intake.progress import LoadProgress

HEADER_SCAN_ROWS = 30
#: Files at least this big go through Arrow's multi-threaded CSV parser (smaller ones are
#: quicker with Python's, which has no start-up cost).
FAST_CSV_MIN_BYTES = 2 * 1024 * 1024
_ARROW_ENCODING = {"utf-8": "utf8", "cp1252": "cp1252", "latin-1": "latin1"}
STREAM_ROWS = 50_000  # rows per batch when Python's reader streams a file
MAX_FIELD_CHARS = 32 * 1024 * 1024  # one cell; Python's csv default (128 KiB) is too small
CSV_SUFFIXES = {".csv", ".txt", ".tsv", ".psv", ".dat"}
XLSX_SUFFIXES = {".xlsx", ".xlsm"}


class UnsupportedFileError(ValueError):
    pass


@dataclass
class RawTable:
    """A client file as text: cleaned headers plus an Arrow table of string columns.

    ``table`` has one string column per header plus ``_row_no`` (1-based row in the file).
    With ``read_file(..., stream=True)`` a large delimited file may come as a
    ``pa.RecordBatchReader`` instead (read once, in order, with bounded memory); then
    ``verify()`` must be called after it is consumed: ``False`` means the fast reader met
    something it cannot number exactly (blank lines, line breaks inside values) and the file
    must be read again with ``fast=False``.
    """

    headers: list[str]
    table: pa.Table | pa.RecordBatchReader
    header_row: int
    sheet: str | None = None
    warnings: list[str] = field(default_factory=list)
    verify: Callable[[], bool] | None = None
    #: After a streamed table is consumed: rows with fewer or more values than the header.
    uneven: Callable[[], int] | None = None

    @property
    def num_rows(self) -> int:
        if isinstance(self.table, pa.RecordBatchReader):
            raise TypeError("a streamed table has no row count until it is read")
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
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except (zipfile.BadZipFile, InvalidFileException, KeyError) as exc:
        # Password-protected workbooks are not zip files, nor are .xls files renamed .xlsx.
        raise UnsupportedFileError(
            f"{path.name}: not a readable .xlsx file. It may be password-protected, damaged "
            "or an older .xls file: open it in Excel, remove any password and save as .xlsx"
        ) from exc
    try:
        if sheet is not None:
            if sheet not in wb.sheetnames:
                names = ", ".join(wb.sheetnames)
                raise UnsupportedFileError(f"{path.name}: no sheet {sheet!r} (sheets: {names})")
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
    with path.open("rb") as f:
        raw = f.read(65536)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        # Excel's "Unicode Text" export: UTF-16 with a byte-order mark, tab-delimited.
        text, encoding = raw[: len(raw) // 2 * 2].decode("utf-16", errors="ignore"), "utf-16"
    else:
        try:
            text, encoding = _decode_head(raw, full=len(raw) < 65536), "utf-8"
        except UnicodeDecodeError:
            # Windows exports (Excel "CSV", most core-banking tools) are cp1252; latin-1
            # takes any byte, for the few that cp1252 leaves undefined.
            try:
                text, encoding = raw.decode("cp1252"), "cp1252"
            except UnicodeDecodeError:
                text, encoding = raw.decode("latin-1"), "latin-1"
    if path.suffix.lower() == ".tsv":
        return "\t", encoding
    # The delimiter is the candidate that appears most often across the first lines.
    lines = [ln for ln in text.splitlines()[:HEADER_SCAN_ROWS] if ln.strip()]
    counts = {d: sum(ln.count(d) for ln in lines) for d in (",", "|", "\t", ";")}
    delim = max(counts, key=lambda d: counts[d]) if any(counts.values()) else ","
    return delim, encoding


def _decode_head(raw: bytes, full: bool) -> str:
    """Decode a UTF-8 sample. A sample cut from a longer file may end inside a character,
    so up to 3 trailing bytes may be dropped; anything else invalid raises."""
    for cut in range(1 if full else 4):
        try:
            return raw[: len(raw) - cut].decode("utf-8-sig")
        except UnicodeDecodeError:
            if cut == (0 if full else 3):
                raise
    raise AssertionError("unreachable")


def _count_lines(path: Path, progress: LoadProgress | None = None) -> tuple[int, int]:
    """Physical lines in the file, and how many of the last ones are blank."""
    lines, last = 0, b""
    size, done = max(path.stat().st_size, 1), 0
    with path.open("rb") as f:
        while chunk := f.read(64 * 1024 * 1024):
            lines += chunk.count(b"\n")
            last = (last + chunk)[-65536:]
            done += len(chunk)
            if progress:
                progress.at(done / size)
    if last and not last.endswith(b"\n"):
        lines += 1
    tail = last.split(b"\n")
    if tail and tail[-1] == b"":
        tail.pop()  # the newline that ends the last line
    blank = 0
    for ln in reversed(tail):
        if ln.strip():
            break
        blank += 1
    return lines, blank


def _fast_body(
    path: Path,
    headers: list[str],
    delim: str,
    encoding: str,
    data_line: int,
    stream: bool,
    progress: LoadProgress | None = None,
) -> tuple[pa.Table | pa.RecordBatchReader, Callable[[], bool]]:
    """The data rows from physical line ``data_line`` on, parsed by Arrow in C++.

    ``_row_no`` is ``data_line`` plus the record's position, which is exact only when every
    record is one line and no line is blank; ``verify`` checks that by counting lines.
    """
    width = len(headers)
    with path.open("rb") as f:
        for _ in range(data_line - 1):
            f.readline()
        offset = f.tell()
    total_lines, trailing_blank = _count_lines(path, progress)
    expected = max(0, total_lines - (data_line - 1) - trailing_blank)
    src = pa.OSFile(str(path), "rb")
    src.seek(offset)
    names = [f"c{i}" for i in range(width)]
    reader = pacsv.open_csv(
        src,
        read_options=pacsv.ReadOptions(
            column_names=names, encoding=_ARROW_ENCODING[encoding], block_size=8 << 20
        ),
        parse_options=pacsv.ParseOptions(delimiter=delim, newlines_in_values=False),
        convert_options=pacsv.ConvertOptions(
            column_types={n: pa.string() for n in names},
            strings_can_be_null=False,
            quoted_strings_can_be_null=False,
        ),
    )
    schema = pa.schema([pa.field(h, pa.string()) for h in headers] + [("_row_no", pa.int64())])
    seen = [0]

    def batches() -> Iterator[pa.RecordBatch]:
        try:
            for b in reader:
                n = b.num_rows
                row_no = pa.array(range(data_line + seen[0], data_line + seen[0] + n), pa.int64())
                seen[0] += n
                if progress and stream:
                    progress.at(seen[0] / max(expected, 1))
                cols = list(b.columns)
                blank = None
                for c in cols:
                    empty = pc.equal(pc.utf8_trim_whitespace(c), "")
                    blank = empty if blank is None else pc.and_(blank, empty)
                out = pa.RecordBatch.from_arrays([*cols, row_no], schema=schema)
                if blank is not None and pc.any(blank).as_py():
                    out = out.filter(pc.invert(blank))
                yield out
        finally:
            src.close()

    def verify() -> bool:
        return seen[0] == expected

    rbr = pa.RecordBatchReader.from_batches(schema, batches())
    if stream:
        return rbr, verify
    return rbr.read_all(), verify


def read_delimited(
    path: Path,
    known: set[str],
    header_row: int | None = None,
    stream: bool = False,
    fast: bool = True,
    progress: LoadProgress | None = None,
) -> RawTable:
    """Read a delimited text file with Python's csv module.

    ``_row_no`` is the physical line number where the record starts, so it stays exact when
    the file has blank lines or quoted line breaks. Rows are converted to Arrow in batches to
    keep memory bounded on large files.
    """
    delim, encoding = _sniff(path)
    csv.field_size_limit(max(csv.field_size_limit(), MAX_FIELD_CHARS))
    fast = fast and encoding in _ARROW_ENCODING and path.stat().st_size >= FAST_CSV_MIN_BYTES
    if fast:
        raw = _read_delimited(
            path, known, header_row, delim, encoding, fast=True, stream=stream, progress=progress
        )
        if raw is not None:
            if stream:
                return raw
            ok = raw.verify is not None and raw.verify()
            if ok:
                raw.verify = None
                return raw
    if stream:
        # Decided for the whole file first: rows already streamed cannot be decoded again.
        encoding = _whole_encoding(path, encoding)
        raw = _read_delimited(
            path, known, header_row, delim, encoding, stream=True, progress=progress
        )
        assert raw is not None
        return raw
    try:
        return _read_delimited(path, known, header_row, delim, encoding)
    except UnicodeDecodeError:
        if encoding != "utf-8":
            raise
        # UTF-8 at the start, other bytes further on: a Windows export after all.
        try:
            return _read_delimited(path, known, header_row, delim, "cp1252")
        except UnicodeDecodeError:
            return _read_delimited(path, known, header_row, delim, "latin-1")


def _whole_encoding(path: Path, encoding: str) -> str:
    """The first of ``encoding``, cp1252 and latin-1 that decodes the whole file."""
    for enc in dict.fromkeys((encoding, "cp1252")):
        dec = codecs.getincrementaldecoder(enc)()
        try:
            with path.open("rb") as f:
                while chunk := f.read(16 << 20):
                    dec.decode(chunk)
                dec.decode(b"", final=True)
            return enc
        except UnicodeDecodeError:
            continue
    return "latin-1"


def _row_stream(
    path: Path,
    headers: list[str],
    delim: str,
    encoding: str,
    skip: int,
    header_line: int,
    progress: LoadProgress | None,
) -> RawTable:
    """The rows after the first ``skip`` records, read by Python's csv module in batches:
    slower than Arrow, but it takes irregular rows and quoted line breaks, with exact row
    numbers and bounded memory. Rows whose number of values differs from the header's are
    counted (missing values are blank, extra ones are dropped)."""
    width = len(headers)
    schema = pa.schema([pa.field(h, pa.string()) for h in headers] + [("_row_no", pa.int64())])
    uneven = [0]

    def batch(buf: list[tuple[int, list[str]]]) -> pa.RecordBatch:
        rows = [(n, r) for n, r in buf if any(c.strip() for c in r)]
        # A delimiter at the end of each row only adds blanks: not a problem.
        uneven[0] += sum(1 for _, r in rows if len(r) < width or any(c.strip() for c in r[width:]))
        cols = [[(r[j] if j < len(r) else None) for _, r in rows] for j in range(width)]
        arrays = [pa.array(c, type=pa.string()) for c in cols]
        arrays.append(pa.array([n for n, _ in rows], type=pa.int64()))
        return pa.RecordBatch.from_arrays(arrays, schema=schema)

    def batches() -> Iterator[pa.RecordBatch]:
        size = max(path.stat().st_size, 1)
        with path.open("rb") as raw:
            text = io.TextIOWrapper(
                raw, encoding="utf-8-sig" if encoding == "utf-8" else encoding, newline=""
            )
            reader = csv.reader(text, delimiter=delim)
            for _ in range(skip):
                next(reader)
            line = reader.line_num + 1
            buf: list[tuple[int, list[str]]] = []
            for rec in reader:
                buf.append((line, rec))
                line = reader.line_num + 1
                if len(buf) >= STREAM_ROWS:
                    yield batch(buf)
                    buf = []
                    if progress:
                        progress.at(raw.tell() / size)
            yield batch(buf)

    return RawTable(
        headers=headers,
        table=pa.RecordBatchReader.from_batches(schema, batches()),
        header_row=header_line,
        uneven=lambda: uneven[0],
    )


def _read_delimited(
    path: Path,
    known: set[str],
    header_row: int | None,
    delim: str,
    encoding: str,
    fast: bool = False,
    stream: bool = False,
    progress: LoadProgress | None = None,
) -> RawTable | None:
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
        if fast:
            # Arrow reads from the line after the header, which must be found by counting
            # lines: so every record up to the header must be exactly one line.
            if any(n != i + 1 for i, (n, _) in enumerate(head[: h + 2])):
                return None
            try:
                table, verify = _fast_body(
                    path, headers, delim, encoding, header_line + 1, stream, progress
                )
            except (pa.ArrowException, UnicodeDecodeError):
                return None
            return RawTable(headers=headers, table=table, header_row=header_line, verify=verify)
        if stream:
            return _row_stream(path, headers, delim, encoding, h + 1, header_line, progress)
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
    path: str | Path,
    known: set[str],
    sheet: str | None = None,
    header_row: int | None = None,
    stream: bool = False,
    fast: bool = True,
    progress: LoadProgress | None = None,
) -> RawTable:
    """Read any supported client file. ``known`` is the set of normalised aliases used to
    find the header row (``Dictionary.alias_index`` keys). ``stream``: see :class:`RawTable`;
    ``fast=False`` forces Python's CSV reader."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in XLSX_SUFFIXES:
        return read_xlsx(path, known, sheet=sheet, header_row=header_row)
    if suffix in CSV_SUFFIXES:
        return read_delimited(
            path, known, header_row=header_row, stream=stream, fast=fast, progress=progress
        )
    raise UnsupportedFileError(
        f"{path.name}: {suffix or 'no extension'} is not supported "
        "(use CSV, TXT or XLSX; fixed-width and .xls are not supported yet)"
    )


def peek_headers(path: str | Path, known: set[str]) -> list[str]:
    """The header row of a client file, read from its first rows only (to suggest which
    report a file is before loading it)."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in XLSX_SUFFIXES:
        try:
            wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        except (zipfile.BadZipFile, InvalidFileException, KeyError) as exc:
            raise UnsupportedFileError(f"{path.name}: not a readable .xlsx file") from exc
        try:
            ws = next(
                (w for w in wb.worksheets if any(True for _ in w.iter_rows(max_row=1))),
                wb.worksheets[0],
            )
            rows = [
                [cell_to_text(v) for v in r]
                for r in ws.iter_rows(max_row=HEADER_SCAN_ROWS, values_only=True)
            ]
        finally:
            wb.close()
    elif suffix in CSV_SUFFIXES:
        delim, encoding = _sniff(path)
        with path.open(encoding=encoding, errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter=delim)
            rows = []
            for r in reader:
                rows.append([c if c != "" else None for c in r])
                if len(rows) >= HEADER_SCAN_ROWS:
                    break
    else:
        raise UnsupportedFileError(f"{path.name}: {suffix or 'no extension'} is not supported")
    if not rows:
        return []
    return [h for h in clean_headers(rows[find_header_row(rows, known)]) if h]


def sample_column(path: str | Path, raw: RawTable, column: str) -> list[str]:
    """Values of one column from the start, middle and end of a client file, without reading
    the rest: enough to see which month a file is for."""
    if isinstance(raw.table, pa.Table):
        return [v for v in raw.table.column(column).unique().to_pylist() if v]
    path = Path(path)
    delim, encoding = _sniff(path)
    if encoding == "utf-16":  # a jump may land inside a character
        return []
    at, size, chunk = raw.headers.index(column), path.stat().st_size, 1 << 16
    out: set[str] = set()
    with path.open("rb") as f:
        for part in range(9):
            start = max(size - chunk, 0) * part // 8
            f.seek(start)
            lines = f.read(chunk).decode(encoding, errors="replace").splitlines()
            # The first line is cut by the jump (or is the header), the last by the chunk.
            lines = lines[1 if start else raw.header_row : -1]
            for row in csv.reader(lines, delimiter=delim):
                if len(row) == len(raw.headers) and row[at].strip():
                    out.add(row[at])
    return sorted(out)
