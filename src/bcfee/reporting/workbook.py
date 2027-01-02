"""The analytics workbook: one Excel file per export, plus CSVs for the full exception lists.

The same layout and house style as the Loans Analytics workbook. Written once to
``exports/run_id=<run>/Analytics_Workbook_<stamp>.xlsx``, with a sibling folder
``Analytics_Workbook_<stamp>_csv/`` holding every exception list in full (an Excel sheet
stops at about 10 lakh rows; a client book can produce more). Sheets, in order:

1. **How to use** - what each sheet is for, with links, the colour key, the run and the
   settings.
2. **Summary** - headline numbers, coverage by Type of Analytics and by fee stream (F1 to
   F9, recomputed vs booked), exceptions by branch and product, with charts.
3. **MIS and Charts** - fee recomputed vs booked by month and stream,
   Average Standard AUM, DPD mix, 90+ DPD %, collections over 90 DPD, complaints, and the
   exceptions by type, test, branch and product. Each chart has its data beside it.
4. **Basic Analytics** / **Fraud Risk Analytics** - the programs in their own 15 columns
   (Analytics Code ... Team Conclusion) with Status, Total population, Exception Count and
   Sample Size from the run, then severity, open items, amount at risk, links to the
   exceptions, the parameters used and the sign-off.
5. **Exception register** - every exception in plain words: the finding, the record (by its
   standard column name), the loan's terms and the review decision.
6. **LAN-wise exceptions** - CSV only (``lan_wise_exceptions.csv``): one row per LAN with
   every test that flagged it and a traceable risk score.
7. **BC fee schedule** - per fee stream the tests and results with the fee recomputed vs
   booked over the review period, and the recomputation by month and stream.
   **BC fee computation** - the base and performance fee per tranche (one branch's loans
   disbursed in one month) for every month, on the tranche's average Standard AUM, with
   live Excel formulas. Its CSV ``bc_fee_computation.csv`` has every row.
8. **Control totals** / **Data profile** - row counts and totals per file, and a
   column-by-column profile (filled, missing, distinct, min, max, total).
9. **Review and sign-off** - preparer and reviewer of each test, review notes, audit trail.
10. **Configuration** - the engagement settings, review period, bank holidays, team and
    every test parameter (default and the value used), as set in Analytics settings.
11. **Exc - <report>** - one sheet per client report with a long exception list, with each
    test's own detail fields. A long list is capped in Excel; its CSV holds it all.

Formatting follows the audit-program master file: Aptos Narrow, navy headers, light-blue
group rows, yellow input cells with blue text for the auditor, no gridlines, a working-paper
header block on every sheet, text columns 45 wide and the rest 15, wrap on headers only.
"""

from __future__ import annotations

import csv
import json
import shutil
import time
from collections.abc import Callable, Iterator
from copy import copy
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import duckdb
import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ERROR_CODES, ILLEGAL_CHARACTERS_RE
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.compat import safe_string
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import to_excel
from openpyxl.xml.constants import SHEET_MAIN_NS

from bcfee.dictionary import load_dictionary
from bcfee.reporting import insights, summary
from bcfee.reporting.results import RunData, _eng, check_table, load_run, new_export, program_name
from bcfee.storage import Engagement, Manifest
from bcfee.storage.parquet import LayerWriteError
from bcfee.timeutil import ist_text
from bcfee.types import quote_ident, sql_str

EXCEL_MAX_ROWS = 1_048_576
#: Rows per Excel sheet before a list is capped (the CSV always has every row).
ROWS_PER_SHEET = 1_000_000
#: The exception register sheet: a sheet of lakhs of rows takes minutes to write and is slow to
#: open. The CSV beside the workbook has every row.
REGISTER_ROWS = 100_000

#: The steps of an export: share of the time on a book of two months (2.8 crore rows), and
#: what the auditor sees.
STEPS = {
    "start": (10, "Reading the results and the loans"),
    "files": (30, "Exception lists"),
    "summary": (7, "Summary, charts and month on month"),
    "register": (15, "Exception register"),
    "loans": (8, "List by loan"),
    "fee": (16, "BC fee computation"),
    "inputs": (7, "Input reports, samples and data profile"),
    "save": (7, "Saving the workbook"),
}


class Steps:
    """Tells ``report(fraction, label)`` how far an export has got, and times each step."""

    def __init__(self, report: Callable[[float, str], None] | None = None) -> None:
        self.report, self.seconds = report, {}
        self._key, self._since = "", 0.0

    def at(self, key: str, part: float = 0.0) -> None:
        now = time.monotonic()
        if key != self._key:
            self.close(now)
            self._key, self._since = key, now
        if self.report:
            before = sum(w for w, _ in list(STEPS.values())[: list(STEPS).index(key)])
            share, label = STEPS[key]
            total = sum(w for w, _ in STEPS.values())
            self.report((before + share * min(max(part, 0.0), 1.0)) / total, label)

    def close(self, now: float | None = None) -> None:
        if self._key:
            spent = (now or time.monotonic()) - self._since
            self.seconds[self._key] = round(self.seconds.get(self._key, 0) + spent, 1)
            self._key = ""


# --- house style (from the audit-program master file) -----------------------------------
FONT = "Aptos Narrow"
NAVY = "1F3864"
_F = Font(name=FONT, size=11)
_F_BOLD = Font(name=FONT, size=11, bold=True)
_F_HEAD = Font(name=FONT, size=11, bold=True, color="FFFFFF")
_F_TITLE = Font(name=FONT, size=14, bold=True, color="FFFFFF")
_F_SECTION = Font(name=FONT, size=11, bold=True, color=NAVY)
_F_INPUT = Font(name=FONT, size=11, color="0000FF")
_F_NOTE = Font(name=FONT, size=10, italic=True, color="595959")
_F_LINK = Font(name=FONT, size=11, color="0563C1", underline="single")
_FILL_HEAD = PatternFill("solid", fgColor=NAVY)
_FILL_GROUP = PatternFill("solid", fgColor="DDEBF7")
_FILL_SECTION = PatternFill("solid", fgColor="D9E1F2")
_FILL_LABEL = PatternFill("solid", fgColor="F2F2F2")
_FILL_INPUT = PatternFill("solid", fgColor="FFF2CC")
_FILL_SEV = {
    "High": PatternFill("solid", fgColor="F8CBAD"),
    "Medium": PatternFill("solid", fgColor="FFE699"),
    "Low": PatternFill("solid", fgColor="E2EFDA"),
}
_FILL_STATUS = {
    "Run, exceptions to review": PatternFill("solid", fgColor="FCE4D6"),
    "Run failed": PatternFill("solid", fgColor="F8CBAD"),
    "Reviewed": PatternFill("solid", fgColor="E2EFDA"),
    "Run, no exceptions": PatternFill("solid", fgColor="E2EFDA"),
    "Not run, data not received": PatternFill("solid", fgColor="EDEDED"),
}
_UNLOCKED = Protection(locked=False)
_THIN = Side(style="thin", color="BFBFBF")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)
_WRAP = Alignment(wrap_text=True, vertical="center")
_TOP = Alignment(vertical="top")
TEXT_WIDTH, OTHER_WIDTH = 45, 15
#: Indian digit grouping (12,34,56,789.00).
INR = "[>=10000000]##\\,##\\,##\\,##0.00;[>=100000]##\\,##\\,##0.00;##,##0.00"
_FMT = {
    "amount": INR,
    "int": "#,##0",
    "num": "#,##0.00",
    "pct": "0.00",
    "date": "dd-mmm-yyyy",
}
HEADER_ROWS = 9  # the working-paper block above every table


@dataclass(frozen=True)
class Col:
    header: str
    key: str
    kind: str = "code"  # text | code | amount | int | num | pct | date | link

    @property
    def width(self) -> int:
        return TEXT_WIDTH if self.kind == "text" else OTHER_WIDTH


@dataclass
class Ctx:
    engagement: str
    period: str
    firm: str
    password: str
    run_id: str
    run_at: str
    as_on: date | None
    csv_dir: Path
    csv_rel: str
    cap: int
    files: dict = field(default_factory=dict)  # test ref -> its exception file


# --- cells ---------------------------------------------------------------------------------


_PLAIN = frozenset((int, bool, Decimal, date, datetime))


def _clean(v: Any) -> Any:
    if v is None or type(v) in _PLAIN:
        return v
    if type(v).__module__.startswith(("numpy", "pandas")):
        if pd.isna(v):
            return None
        if isinstance(v, pd.Timestamp):
            v = v.to_pydatetime()
            return v.date() if v.time() == datetime.min.time() else v
        if hasattr(v, "item"):
            v = v.item()
    if isinstance(v, dict | list):
        v = json.dumps(v, default=str)
    if isinstance(v, str):
        v = ILLEGAL_CHARACTERS_RE.sub("", v)
    if isinstance(v, float) and v != v:  # NaN
        return None
    return v


_STYLES: dict[tuple, Any] = {}


def _cell(ws, v, font=_F, fill=None, fmt=None, align=None, border=None, formula=False):
    """A cell holding ``v``. Text from client files and reviewers is never a formula;
    ``formula=True`` is for this module's own formulas."""
    v = _clean(v)
    c = WriteOnlyCell(ws, value=v)
    if isinstance(v, str) and v.startswith("=") and not formula:
        c.data_type = "s"
    # Registering a style with the workbook is slow; do it once per combination.
    key = (id(ws.parent), id(font), id(fill), fmt, id(align), id(border))
    cached = _STYLES.get(key)
    if cached is not None:
        c._style = copy(cached)
        return c
    c.font = font
    if fill is not None:
        c.fill = fill
        if fill is _FILL_INPUT:  # the team's cells stay editable on a protected sheet
            c.protection = _UNLOCKED
    if fmt:
        c.number_format = fmt
    if align is not None:
        c.alignment = align
    if border is not None:
        c.border = border
    _STYLES[key] = copy(c._style)
    return c


def _link(ws, target: str, text: str, external: bool = False):
    t = target.replace('"', "'")
    ref = t if external else f"#{t}"
    return _cell(
        ws, f'=HYPERLINK("{ref}","{text.replace(chr(34), chr(39))}")', _F_LINK, formula=True
    )


def _sheet_ref(title: str, cell: str = "A1") -> str:
    return "'" + title.replace("'", "''") + "'!" + cell


def _value_parts(col: Col, v: Any, fill=None) -> tuple[Any, Any, str | None]:
    """The value, fill and number format of a table cell."""
    if col.kind in ("amount", "num", "pct") and isinstance(v, str):
        try:
            v = Decimal(v)
        except ArithmeticError:
            pass
    if isinstance(v, Decimal) and col.kind == "int":
        v = int(v)
    fmt = _FMT.get(col.kind)
    if isinstance(v, datetime):
        v = v.replace(tzinfo=None)
    if isinstance(v, date) and not fmt:
        fmt = _FMT["date"]
    if col.key == "severity" and fill is None:
        fill = _FILL_SEV.get(v)
    if col.key in ("status", "run_status") and fill is None:
        fill = _FILL_STATUS.get(v)
    if col.key == "risk_rating" and fill is None:
        fill = _FILL_SEV.get(v)
    return v, fill, fmt


def _value_cell(ws, col: Col, v: Any, fill=None):
    v, fill, fmt = _value_parts(col, v, fill)
    return _cell(ws, v, fill=fill, fmt=fmt, align=_TOP, border=_BORDER)


def _cell_xml(at: str, style: int, v: Any, formula: bool = False) -> str:
    """The XML openpyxl writes for this cell, made directly: a full book's tables have
    millions of cells, and building an object for each takes minutes."""
    if v is None or v == "":
        return f'<c r="{at}" s="{style}" />'
    if isinstance(v, str):
        if formula:
            return f'<c r="{at}" s="{style}"><f>{escape(v[1:])}</f><v /></c>'
        v = v[:32767]  # Excel's limit for a cell
        if v in ERROR_CODES:
            return f'<c r="{at}" s="{style}" t="e"><v>{v}</v></c>'
        keep = ' xml:space="preserve"' if v != v.strip() or "\n" in v else ""
        return f'<c r="{at}" s="{style}" t="inlineStr"><is><t{keep}>{escape(v)}</t></is></c>'
    if isinstance(v, bool):
        return f'<c r="{at}" s="{style}" t="b"><v>{int(v)}</v></c>'
    if isinstance(v, date):
        v = to_excel(v)
    return f'<c r="{at}" s="{style}" t="n"><v>{safe_string(v)}</v></c>'


class _Rows(str):
    """The XML of whole rows, ``count`` of them."""

    count = 0


def _sql_cell(x: str, kind: str, at: str, sid: int) -> tuple[str, str]:
    """SQL for the CSV field and the cell XML of ``x``, a column of DuckDB type ``kind``: what
    :class:`_CsvOut` and :func:`_cell_xml` write, made for all rows at once."""
    head = f"'<c r=\"{at}' || _r || '\" s=\"{sid}\"'"
    if kind == "VARCHAR":
        x = f"regexp_replace({x}, '[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f]', '', 'g')"
        v = f"left({x}, 32767)"
        esc = f"replace(replace(replace({v}, '&', '&amp;'), '<', '&lt;'), '>', '&gt;')"
        errors = ", ".join(sql_str(c) for c in ERROR_CODES)
        xml = (
            f"CASE WHEN {x} IS NULL OR {x} = '' THEN {head} || ' />' "
            f"WHEN {v} IN ({errors}) THEN {head} || ' t=\"e\"><v>' || {v} || '</v></c>' "
            f'ELSE {head} || \' t="inlineStr"><is><t xml:space="preserve">\' || {esc} '
            "|| '</t></is></c>' END"
        )
        field = (
            f"CASE WHEN regexp_matches({x}, '[,\"\\r\\n]') "
            f"THEN '\"' || replace({x}, '\"', '\"\"') || '\"' ELSE coalesce({x}, '') END"
        )
        return field, xml
    if kind == "DATE":
        field, num = f"strftime({x}, '%Y-%m-%d')", f"date_diff('day', DATE '1899-12-30', {x})"
    else:
        if kind == "DOUBLE":
            x = f"CASE WHEN isfinite({x}) THEN {x} END"
        field = num = f"CAST({x} AS VARCHAR)"
    xml = f"coalesce({head} || ' t=\"n\"><v>' || {num} || '</v></c>', {head} || ' />')"
    return f"coalesce({field}, '')", xml


def _row_stream(ws, sheet: Sheet):
    """Takes the sheet's rows as they are appended: a list of cells, a row's cells as ready
    XML (a string), or many whole rows (:class:`_Rows`)."""
    xf = ws._writer.xf.send(True)
    with xf.element("sheetData"):
        n = 1
        try:
            while True:
                sheet.at = n
                row = yield
                if isinstance(row, _Rows):
                    if callable(raw := getattr(xf, "_file", None)):
                        raw(row)
                    else:
                        from lxml import etree

                        for el in etree.fromstring(f'<x xmlns="{SHEET_MAIN_NS}">{row}</x>'):
                            xf.write(el)
                    n += row.count
                    continue
                if not isinstance(row, str):
                    ws._writer.write_row(xf, ws._values_to_row(row, n), n)
                elif callable(raw := getattr(xf, "_file", None)):
                    raw(f'<row r="{n}">{row}</row>')
                else:  # lxml is installed and openpyxl writes with it: it takes elements only
                    from lxml import etree

                    xf.write(etree.fromstring(f'<row xmlns="{SHEET_MAIN_NS}" r="{n}">{row}</row>'))
                n += 1
        except GeneratorExit:
            pass
    ws._writer.xf.send(None)


# --- sheets --------------------------------------------------------------------------------


class Sheet:
    """A write-only sheet with the working-paper header block and one main table."""

    def __init__(
        self,
        wb: Workbook,
        title: str,
        ref: str,
        objective: str,
        cols,
        ctx: Ctx,
        widths: list[int] | None = None,
        freeze_col: str = "A",
    ):
        self.ws = wb.create_sheet(title)
        self.title = title
        self.cols = list(cols)
        self.ctx = ctx
        ws = self.ws
        ws.sheet_view.showGridLines = False
        if ctx.password:
            # Lock everything but the yellow input cells; filtering, sorting and resizing
            # columns stay allowed so the sheet can still be worked.
            p = ws.protection
            p.sheet, p.password = True, ctx.password
            p.autoFilter = p.sort = p.formatColumns = p.formatRows = False
            p.selectLockedCells = p.selectUnlockedCells = False
        ws.sheet_view.zoomScale = 90
        ws_widths = widths or [c.width for c in self.cols]
        for i, w in enumerate(ws_widths):
            ws.column_dimensions[get_column_letter(i + 1)].width = w
        ws.freeze_panes = f"{freeze_col}{HEADER_ROWS + 2}" if self.cols else None
        self.at = 1  # the row the next append writes
        self._sids: dict[tuple, int] = {}
        ws._get_writer()
        ws._rows = _row_stream(ws, self)
        next(ws._rows)
        n = max(len(ws_widths), 4)
        ws.append(
            [_cell(ws, title, _F_TITLE, _FILL_HEAD)]
            + [_cell(ws, None, fill=_FILL_HEAD) for _ in range(n - 1)]
        )
        info = (
            ("Audit firm", ctx.firm or None, not ctx.firm),
            ("Client / engagement", ctx.engagement, False),
            ("Period", ctx.period, False),
            ("WP reference", f"{ref} · run {ctx.run_id[:8]} · {ctx.run_at}", False),
            ("Prepared by / date", None, True),
            ("Reviewed by / date", None, True),
            ("Objective", objective, False),
        )
        for label, v, inp in info:
            ws.append(
                [
                    _cell(ws, label, _F_BOLD, _FILL_LABEL, border=_BORDER),
                    _cell(
                        ws,
                        v,
                        _F_INPUT if inp else _F_BOLD,
                        _FILL_INPUT if inp else None,
                        border=_BORDER if inp else None,
                    ),
                ]
            )
        ws.append([])
        self.row = HEADER_ROWS  # rows written so far
        if self.cols:
            self.header()

    def header(self, cols=None) -> None:
        cols = cols or self.cols
        self.ws.append(
            [
                _cell(self.ws, c.header, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER)
                for c in cols
            ]
        )
        self.row += 1
        self.header_row = self.row

    def append(self, cells: list) -> None:
        self.ws.append(cells)
        self.row += 1

    def record(self, rec: dict, fills: dict | None = None) -> None:
        self.values([rec.get(c.key) for c in self.cols], fills)

    def values(self, vals: list, fills: dict | None = None, formulas: dict | None = None) -> None:
        """Append a table row: a value per column, or its formula from ``formulas``."""
        n, out = str(self.at), []
        for i, (c, v) in enumerate(zip(self.cols, vals, strict=True), 1):
            f = formulas.get(c.key) if formulas else None
            if f:
                v, fill, fmt = f.format(r=n), None, _FMT[c.kind]
            else:
                v, fill, fmt = _value_parts(c, _clean(v), fills.get(c.key) if fills else None)
            out.append(_cell_xml(get_column_letter(i) + n, self._style(fmt, fill), v, bool(f)))
        self.ws._rows.send("".join(out))
        self.row += 1

    def table(self, con, df: pd.DataFrame, out: _CsvOut, cap: int, formulas: dict) -> None:
        """Write ``df`` to the CSV ``out``, and its first ``cap`` rows to the sheet. The text of
        the rows is made in DuckDB: a full book has lakhs of tranches, and a minute of work
        cell by cell."""
        size = 100_000
        df = df[[c.key for c in self.cols]]
        for at in range(0, len(df), size):
            part = df.iloc[at : at + size]
            con.register("_table", part.assign(_i=range(len(part))))
            kinds = {
                name: "DATE" if kind.startswith("TIMESTAMP") else kind
                for name, kind, *_ in con.execute("DESCRIBE _table").fetchall()
            }
            fields, cells = [], []
            for i, c in enumerate(self.cols, 1):
                f = formulas.get(c.key)
                kind, x = kinds[c.key], f"_table.{quote_ident(c.key)}"
                if kind == "DATE":
                    x = f"CAST({x} AS DATE)"
                fmt = _FMT.get(c.kind) or (_FMT["date"] if kind == "DATE" else None)
                field, xml = _sql_cell(x, kind, get_column_letter(i), self._style(fmt))
                if f:
                    sid, letter = self._style(_FMT[c.kind]), get_column_letter(i)
                    text = sql_str(escape(f[1:])).replace("{r}", "' || _r || '")
                    xml = (
                        f"'<c r=\"{letter}' || _r || '\" s=\"{sid}\"><f>' || {text} "
                        "|| '</f><v /></c>'"
                    )
                fields.append(field)
                cells.append(xml)
            show = max(min(cap - at, len(part)), 0)
            text, rows = con.execute(
                f"""SELECT string_agg(line, '' ORDER BY _i),
                           string_agg(xml, '' ORDER BY _i) FILTER (WHERE _i < {show})
                    FROM (SELECT _i, {" || ',' || ".join(fields)} || chr(13) || chr(10) AS line,
                                 '<row r="' || _r || '">' || {" || ".join(cells)} || '</row>' AS xml
                          FROM (SELECT *, CAST(_i + {self.at} AS VARCHAR) AS _r FROM _table)
                               AS _table)"""
            ).fetchall()[0]
            con.unregister("_table")
            out.f.write(text)
            out.rows += len(part)
            if show:
                block = _Rows(rows)
                block.count = show
                self.ws._rows.send(block)
                self.row += show

    def _style(self, fmt: str | None, fill=None) -> int:
        """The style number of a table cell."""
        sid = self._sids.get((id(fill), fmt))
        if sid is None:
            like = _cell(self.ws, None, fill=fill, fmt=fmt, align=_TOP, border=_BORDER)
            sid = self._sids[(id(fill), fmt)] = like.style_id
        return sid

    def note(self, text: str) -> None:
        self.append([_cell(self.ws, text, _F_NOTE)])

    def section(self, text: str, width: int | None = None) -> None:
        n = width or max(len(self.cols), 2)
        self.append(
            [_cell(self.ws, text, _F_SECTION, _FILL_SECTION)]
            + [_cell(self.ws, None, fill=_FILL_SECTION) for _ in range(n - 1)]
        )

    def group(self, text: str) -> None:
        self.append(
            [_cell(self.ws, text, _F_BOLD, _FILL_GROUP, border=_BORDER)]
            + [_cell(self.ws, None, fill=_FILL_GROUP, border=_BORDER) for _ in self.cols[1:]]
        )

    def filter(self) -> None:
        if self.cols and self.row > self.header_row:
            last = get_column_letter(len(self.cols))
            self.ws.auto_filter.ref = f"A{self.header_row}:{last}{self.row}"


# --- data helpers --------------------------------------------------------------------------


def _batches(con: duckdb.DuckDBPyConnection, q: str, size: int = 50_000) -> Iterator[dict]:
    reader = con.sql(q).to_arrow_reader(size)
    for b in reader:
        yield from b.to_pylist()


class _CsvOut:
    def __init__(self, path: Path, cols: list[Col]):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = path.open("w", newline="", encoding="utf-8-sig")
        self.w = csv.writer(self.f)
        self.keys = [c.key for c in cols]
        self.w.writerow([c.header for c in cols])
        self.rows = 0

    def write(self, rec: dict) -> None:
        self.w.writerow(["" if rec.get(k) is None else rec.get(k) for k in self.keys])
        self.rows += 1

    def close(self) -> None:
        self.f.close()


def _safe_title(name: str, used: set[str]) -> str:
    bad = "[]:*?/\\"
    t = "".join("-" if ch in bad else ch for ch in name)[:31]
    base, n = t, 2
    while t.lower() in used:
        t = f"{base[:27]} ({n})"
        n += 1
    used.add(t.lower())
    return t


def _file_slug(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name).strip("_")


# --- the workbook --------------------------------------------------------------------------


_SIGN_COLS = [
    Col("Ref", "ref"),
    Col("Analytic", "title", "text"),
    Col("Status", "status"),
    Col("Prepared by / date", "prepared", "text"),
    Col("Reviewed by / date", "reviewed", "text"),
    Col("Open review notes", "open_notes", "int"),
]


def _signed(x: dict | None) -> str | None:
    if not x:
        return None
    out = f"{x.get('name')} · {ist_text(x.get('at'))}"
    return out + " (earlier run: sign again)" if x.get("stale") else out


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _totals(wb, title, ctx: Ctx, con) -> None:
    cols = [
        Col("Report no", "Report no", "text"),
        Col("Report", "Report"),
        Col("Main amount", "Main amount"),
        Col("Month", "Month", "date"),
        Col("Records (data)", "Records (data)", "int"),
        Col("Amount (data)", "Amount (data)", "amount"),
        Col("Records (CT)", "Records (CT)", "int"),
        Col("Amount (CT)", "Amount (CT)", "amount"),
        Col("Records difference", "Records difference", "int"),
        Col("Amount difference", "Amount difference", "amount"),
        Col("Duplicate description", "dup_note", "text"),
        Col("Extra rows", "dup_rows", "int"),
        Col("Amount of extra rows", "dup_pos", "amount"),
        Col("Team: agreed to / explanation", "agrees", "text"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-08",
        "Each report's records and main amount by month, agreed to the control totals "
        "the team took from the system.",
        cols,
        ctx,
        freeze_col="E",
    )
    df = insights.control_totals(con)
    s.note(
        "Data = the reports the client gave us, as loaded. CT = the control totals file: "
        "record counts and amounts that the audit team takes itself from the Bank's / "
        "BFIL's system (not from the client's extracts), uploaded as its own report 'CT' "
        "in Load data (format: Upload_formats_CT_and_GL.xlsx)."
    )
    s.note(
        "One main amount per report: Portfolio = closing POS of all loans in the month's "
        "tape; Disbursements, Collections, Loan events, Charges, Accounts opened and Cash "
        "transactions = the amount column, by the month of the record's date; Customer "
        "Master, Insurance, Schemes and Complaints = record count only. Test DCI-01 flags "
        "every month that differs."
    )
    if df.empty:
        s.note("No reports loaded.")
        return
    if df["Records (CT)"].isna().all():
        s.note("The control totals file (report CT) was not loaded, so the CT columns are blank.")
    dup = {
        month: (loans, n, pos)
        for month, loans, n, pos in con.execute(
            "SELECT month, count(DISTINCT lan), count(*), sum(closing_pos) FROM v_extra GROUP BY 1"
        ).fetchall()
    }
    for r in df.to_dict("records"):
        r["agrees"] = None
        month = _clean(r["Month"])
        if r["Report no"] == "1" and month in dup:
            loans, r["dup_rows"], r["dup_pos"] = dup[month]
            r["dup_note"] = (
                f"{loans:,} loans are repeated as exact copies of the whole row; the extra rows "
                "are in the records and amount (data)."
            )
        s.record(r, {"agrees": _FILL_INPUT})
    s.filter()


def _profile(wb, title, ctx: Ctx, e: Engagement, con) -> None:
    cols = [
        Col("Report", "Report"),
        Col("File", "File", "text"),
        Col("Tape date", "Tape date", "date"),
        Col("Column (standard)", "Column (standard)"),
        Col("Type", "Type"),
        Col("In file", "In file"),
        Col("Rows", "Rows", "int"),
        Col("Filled", "Filled", "int"),
        Col("Missing", "Missing", "int"),
        Col("Missing %", "Missing %", "pct"),
        Col("Distinct (approx.)", "Distinct (approx.)", "int"),
        Col("Min", "Min"),
        Col("Max", "Max"),
        Col("Total", "Total", "amount"),
        Col("Negatives", "Negatives", "int"),
        Col("Zeros", "Zeros", "int"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-09",
        "Column-by-column profile of every file: completeness, ranges and totals.",
        cols,
        ctx,
        freeze_col="E",
    )
    df = insights.data_profile(e, con)
    s.note(
        "Missing = blank or a null word (NA, NULL, -). A column 'In file: No' was not in "
        "the client's file. Shaded rows have more than 20% missing."
    )
    for r in df.to_dict("records"):
        fills = {}
        if r.get("Missing %") and r["Missing %"] > 20:
            fills = {"Missing %": _FILL_SEV["Medium"], "Missing": _FILL_SEV["Medium"]}
        s.record(r, fills)
    s.filter()


def _signoff_sheet(wb, title, ctx: Ctx, e, rows, so) -> None:
    from bcfee import signoff

    s = Sheet(
        wb,
        title,
        "AW-12",
        "Preparer and reviewer sign-off of each analytic, review notes and the audit trail.",
        _SIGN_COLS,
        ctx,
    )
    ws = s.ws
    for r in rows:
        if r["status"] == "Not started":
            continue
        x = so.get(r["ref"]) or {}
        s.record(
            {
                "ref": r["ref"],
                "title": r["title"],
                "status": r["status"],
                "prepared": _signed(x.get("preparer")),
                "reviewed": _signed(x.get("reviewer")),
                "open_notes": x.get("open_notes") or None,
            }
        )
    s.append([])
    s.section("Review notes", 6)
    heads = ("Ref", "Note", "Raised by / date", "Response", "Cleared by / date", "Status")
    s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, border=_BORDER) for h in heads])
    notes = signoff.notes(e)
    for n in notes:
        s.append(
            [
                _cell(ws, n["ref"] or "General", border=_BORDER),
                _cell(ws, n["text"], align=_WRAP, border=_BORDER),
                _cell(
                    ws,
                    f"{n['raised_by']} · {ist_text(n['raised_at'])}",
                    border=_BORDER,
                ),
                _cell(ws, n["response"], align=_WRAP, border=_BORDER),
                _cell(
                    ws,
                    f"{n['cleared_by']} · {ist_text(n['cleared_at'])}" if n["cleared_at"] else None,
                    border=_BORDER,
                ),
                _cell(ws, n["status"].title(), border=_BORDER),
            ]
        )
    if not notes:
        s.note("No review notes raised.")
    s.append([])
    s.section("Audit trail (latest 2,000 events)", 6)
    heads = ("When (IST)", "Event", "By", "Details", "Windows user", "Id")
    s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, border=_BORDER) for h in heads])
    skip = {"id", "at", "event", "name", "os_user"}
    for ev in list(reversed(signoff.events(e)))[:2000]:
        det = "; ".join(f"{k}: {v}" for k, v in ev.items() if k not in skip and v not in (None, ""))
        s.append(
            [
                _cell(ws, ist_text(ev.get("at"), seconds=True), border=_BORDER),
                _cell(ws, str(ev.get("event", "")).replace("_", " "), border=_BORDER),
                _cell(ws, ev.get("name"), border=_BORDER),
                _cell(ws, det[:500], align=_WRAP, border=_BORDER),
                _cell(ws, ev.get("os_user"), border=_BORDER),
                _cell(ws, ev.get("id"), border=_BORDER),
            ]
        )


_PALETTE = ["1F3864", "7C5CFF", "8DBA1F", "F28C38", "2BB3C0", "E04F5F", "8C96A8", "C9A227"]
_ACCENTS = ["F28C38", "E04F5F", "2BB3C0"]
_SEV_COLORS = ["E04F5F", "F28C38", "B4BCC8"]  # High, Medium, Low


def _style_series(ser, color: str, kind: str) -> None:
    from openpyxl.chart.marker import Marker

    gp = ser.graphicalProperties
    if kind == "line":
        gp.line.solidFill = color
        gp.line.width = 28575  # 2.25 pt
        ser.smooth = False
        ser.marker = Marker(symbol="circle", size=6)
        ser.marker.graphicalProperties = GraphicalProperties(solidFill=color)
        ser.marker.graphicalProperties.line.solidFill = "FFFFFF"
    else:
        gp.solidFill = color
        gp.line.solidFill = color


def _style_axes(ch, title: str | None, fmt: str | None) -> None:
    grid = GraphicalProperties()
    grid.line.solidFill = "E3E6EC"
    ch.y_axis.majorGridlines = ChartLines(spPr=grid)
    for ax in (ch.x_axis, ch.y_axis):
        ax.delete = False
        ax.graphicalProperties = GraphicalProperties()
        ax.graphicalProperties.line.solidFill = "BFC5D0"
    del title  # units are in the chart title; axis titles overlap the tick labels
    if fmt:
        ch.y_axis.number_format = fmt
        ch.y_axis.numFmt.sourceLinked = False if ch.y_axis.numFmt is not None else None
    ch.y_axis.scaling.min = 0 if fmt == "0%" else ch.y_axis.scaling.min


_CHART_ROWS = 20  # rows reserved per chart block (a 9.5 cm chart is about 19 rows)


# --- the workbook --------------------------------------------------------------------------


def write_working_papers(
    engagement: Engagement | str | Path,
    run_id: str | None = None,
    out: Path | None = None,
    max_rows: int | None = None,
    steps: Steps | None = None,
) -> Path:
    """Write the analytics workbook for a run (default: the newest) and its CSV folder;
    return the workbook's path. Exports are new each time; nothing is overwritten."""
    e = _eng(engagement)
    steps = steps or Steps()
    steps.at("start")
    run = load_run(e, run_id)
    if out is None:
        out = new_export(e, run.run_id, "Analytics_Workbook", ".xlsx")
    out = Path(out)
    if out.exists():
        raise LayerWriteError(f"{out} already exists; exports are written once")
    out.parent.mkdir(parents=True, exist_ok=True)
    cap = max(1, min(max_rows or ROWS_PER_SHEET, EXCEL_MAX_ROWS - HEADER_ROWS - 4))
    m = run.manifest
    as_on = date.fromisoformat(str(m["as_on_date"])[:10]) if m.get("as_on_date") else None
    csv_dir = out.with_name(out.stem + "_csv")
    if csv_dir.exists():
        raise LayerWriteError(f"{csv_dir} already exists; exports are written once")
    from bcfee import settings as cfg

    st = cfg.load_settings(e)
    team = st.get("team") or {}
    firm = " · ".join(x for x in (team.get("firm"), team.get("frn") and f"FRN {team['frn']}") if x)
    ctx = Ctx(
        engagement=str(st.get("client") or m.get("engagement") or e.root.name),
        period=period_text(m.get("period_start"), m.get("period_end")),
        firm=firm,
        password=str((st.get("workbook") or {}).get("password") or ""),
        run_id=run.run_id,
        run_at=ist_text(m.get("created_at")),
        as_on=as_on,
        csv_dir=csv_dir,
        csv_rel=csv_dir.name,
        cap=cap,
    )
    con = _catalog(e)
    try:
        _build(out, e, run, ctx, con, steps)
        steps.close()
    except BaseException:  # a half-written export would look like a finished one
        shutil.rmtree(csv_dir, ignore_errors=True)
        out.unlink(missing_ok=True)
        raise
    finally:
        con.close()
    return out


def _d(v: Any) -> date | None:
    if v is None or v == "":
        return None
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def period_text(start: Any, end: Any) -> str:
    """'01-Apr-2026 to 30-Jun-2026': the run's review period, as on every sheet."""
    a, b = _d(start), _d(end)
    f = lambda x: x.strftime("%d-%b-%Y") if x else "-"  # noqa: E731
    return f"{f(a)} to {f(b)}"


def _catalog(e: Engagement) -> duckdb.DuckDBPyConnection:
    """A catalog connection with the helper views, or an empty in-memory one when the
    engagement has no data loaded (the workbook is still written, without fee figures)."""
    try:
        from bcfee.reporting.portfolio import connect

        return connect(e)
    except Exception:  # noqa: BLE001
        if any(r.status == "silver" for r in Manifest.read(e).current_loads()):
            raise  # data is loaded: a workbook without its figures would mislead
        return duckdb.connect()


def _has(con, view: str) -> bool:
    try:
        con.execute(f"SELECT 1 FROM {view} LIMIT 1").fetchall()
        return True
    except duckdb.Error:
        return False


def _build(out: Path, e: Engagement, run: RunData, ctx: Ctx, con, steps: Steps) -> None:
    from bcfee import settings as cfg
    from bcfee import signoff

    rows = check_table(run)
    st = cfg.load_settings(e)
    insights.data_profile(e, con)  # first, while the memory is free; kept for its sheet
    insights.install_profiles(con)
    steps.at("start", 0.3)
    insights.install_exceptions(con, run.exceptions)
    insights.lan_scores(con)
    steps.at("start", 0.7)
    insights.customer_scores(con)
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _checks AS SELECT * FROM (VALUES "
        + ", ".join(
            f"({sql_str(r['ref'])}, {sql_str(r['title'])}, {i}, {sql_str(r['group'] or '')})"
            for i, r in enumerate(rows)
        )
        + ") t(ref, title, ord, grp)"
        if rows
        else "CREATE OR REPLACE TEMP TABLE _checks "
        "(ref VARCHAR, title VARCHAR, ord INT, grp VARCHAR)"
    ).fetchall()
    files = {r.load_id: r.source_name for r in Manifest.read(e).loads}
    report_name = {r.slug: r.name for r in load_dictionary().reports}

    wb = Workbook(write_only=True)
    _STYLES.clear()
    used: set[str] = set()
    sheets = [s for s in ("A4A", "A4B") if any(r["sheet"].upper() == s for r in rows)]
    titles = {
        k: _safe_title(v, used)
        for k, v in (
            ("howto", "How to use"),
            ("summary", "Summary"),
            ("charts", "MIS and Charts"),
            ("moves", "Month on month"),
            *((s.lower(), program_name(s)) for s in sheets),
            ("register", "Exception register"),
            ("xfiles", "Exception files"),
            ("fees", "BC fee schedule"),
            ("tranche", "BC fee computation"),
            ("tranche_once", "BC fee - each loan once"),
            ("inputs", "Input reports"),
            ("samples", "High-risk samples"),
            ("customers", "High-risk customers"),
            ("totals", "Control totals"),
            ("profile", "Data profile"),
            ("signoff", "Review and sign-off"),
            ("config", "Configuration"),
        )
    }
    by_report = [
        (r[0], r[1])
        for r in con.execute(
            "SELECT source_report, count(*), min(c.ord) FROM _x "
            "LEFT JOIN _checks c ON c.ref = _x.check_ref GROUP BY 1 ORDER BY 3, 1"
        ).fetchall()
        if r[0]
    ]
    reports_with_exc = [s for s, _ in by_report]
    # The detailed exception lists are files (exception_files), not sheets.
    rep_title: dict[str, str] = {}
    from bcfee.reporting import exception_files as xf

    steps.at("files")
    xfiles = xf.write_files(
        con, e, rows, ctx.csv_dir, xf.required_by_test(), lambda x: steps.at("files", x)
    )
    steps.at("summary")
    ctx.files = {ref: f for f in xfiles for ref in f.refs}
    so = signoff.state(e, run.run_id)
    fee_ok = _has(con, "v_fee_compare")
    start = (
        _d(run.manifest.get("period_start")) or st["review"].get("period_start") or st["fy_start"]
    )
    end = _d(run.manifest.get("period_end")) or st["review"].get("period_end") or st["fy_end"]
    try:
        fees = summary.by_fee(run, con if fee_ok else None, start, end)
    except Exception:  # noqa: BLE001 - fee reports incomplete
        fees = summary.by_fee(run)

    _howto(wb, titles, sheets, rep_title, report_name, ctx, st, reports_with_exc, run)
    _summary(wb, titles["summary"], ctx, con, run, fees)
    _charts(wb, titles["charts"], ctx, con, fee_ok)
    _month_on_month(wb, titles["moves"], ctx, con)
    for sh in sheets:
        part = [r for r in rows if r["sheet"].upper() == sh]
        _program(wb, titles[sh.lower()], sh, ctx, part, con, rep_title, titles["register"], so)
    steps.at("register")
    _register(wb, titles["register"], ctx, con, files, lambda x: steps.at("register", x))
    steps.at("loans")
    _xfiles_sheet(wb, titles["xfiles"], ctx, xfiles)
    _lanwise(ctx, con, lambda x: steps.at("loans", x))
    steps.at("fee")
    _fee_schedule(wb, titles["fees"], ctx, con, fees, fee_ok, start, end)
    _fee_computation(wb, titles["tranche"], ctx, con, start, end)
    steps.at("fee", 0.5)
    _fee_computation(wb, titles["tranche_once"], ctx, con, start, end, once=True)
    steps.at("inputs")
    wbs = st.get("workbook") or {}
    _input_reports(wb, titles["inputs"], ctx, con, st)
    _risk_list(wb, titles["samples"], ctx, con, "lan", int(wbs.get("risk_samples") or 0))
    _risk_list(wb, titles["customers"], ctx, con, "customer", int(wbs.get("risk_customers") or 0))
    steps.at("inputs", 0.4)
    _totals(wb, titles["totals"], ctx, con)
    _profile(wb, titles["profile"], ctx, e, con)
    _signoff_sheet(wb, titles["signoff"], ctx, e, rows, so)
    _config(wb, titles["config"], ctx, e, st, run)
    steps.at("save")
    wb.save(out)


# --- 1. How to use -----------------------------------------------------------------------


def _howto(wb, titles, sheets, rep_title, report_name, ctx: Ctx, st, reports, run) -> None:
    s = Sheet(
        wb,
        titles["howto"],
        "AW-00",
        "How this workbook is organised and how to use it.",
        [],
        ctx,
        widths=[34, 95, 22],
    )
    ws = s.ws
    s.section("What this workbook is", 3)
    for t in (
        "The output of one run of the Basic Analytics and Fraud Risk Analytics programs over "
        "the client's data: every test in program order, what it found, and the analyses "
        "built on the findings.",
        "Every number traces back to a client file: the Control totals sheet lists each file "
        "read (rows and amount totals), and every exception names its source file and row.",
        "Full exception lists are also saved as CSV files in the folder "
        f"'{ctx.csv_rel}' beside this workbook. Above {min(ctx.cap, REGISTER_ROWS):,} exceptions "
        "the Exception register sheet shows the most severe and largest of each test, so that "
        "this workbook opens quickly; the CSV files have every row.",
    ):
        s.append([_cell(ws, "", _F), _cell(ws, t, _F, align=_WRAP)])
    s.append([])
    s.section("Sheets", 3)
    s.append(
        [_cell(ws, h, _F_HEAD, _FILL_HEAD, border=_BORDER) for h in ("Sheet", "Use it to", "Go to")]
    )
    sheet_help = [
        (
            "summary",
            "See the headline numbers: tests run, exceptions, coverage by Type of Analytics "
            "and by fee stream (recomputed vs booked), exceptions by branch and product.",
        ),
        (
            "charts",
            "See the BC fee and the book in charts: fee recomputed vs booked by month and "
            "stream, Average Standard AUM, DPD mix, 90+ DPD %, collections over 90 DPD, "
            "complaints, and exceptions by type, test, branch and product. Each chart has "
            "its data beside it.",
        ),
    ]
    sheet_help += [
        (
            sh.lower(),
            f"Work through the {program_name(sh)} program in its own columns: status, population, "
            "exception count, sample size and the Team Conclusion (yellow, for the team); "
            "jump to each test's exceptions. Filter Status for what is left to review.",
        )
        for sh in sheets
    ]
    sheet_help += [
        (
            "register",
            "Read every exception in plain words: the finding, the record, the loan's terms "
            "and the review decision. Filter Analytics Code or Severity.",
        ),
        (
            "xfiles",
            "Open the exception files: one per client report for the tests that read only "
            "that report, one per test for the rest, duplicates by report and each "
            "reconciliation on its own, every one with the records behind the exceptions.",
        ),
        (
            "fees",
            "Agree the BC fee: per stream F1 to F9 the tests and their results with the fee "
            "recomputed vs booked over the review period, and the recomputation by month.",
        ),
        (
            "tranche",
            "Recompute the base and performance fee branch-wise: per tranche (a branch's "
            "loans disbursed in one month) the average Standard AUM (NPA and written-off "
            "excluded), 90+ DPD % (GNPA + written-off POS over disbursement), the slab and "
            "the fee, with Excel formulas you can follow. Every row of the Portfolio file is "
            "counted; exact repeated rows are described, counted and valued beside their "
            "tranche.",
        ),
        (
            "tranche_once",
            "The same fee computation with each loan counted once: the extra copies of rows "
            "repeated exactly in the Portfolio file are left out.",
        ),
        (
            "inputs",
            "Reconcile the input reports quarter by quarter, in the Master Reco layout: POS, "
            "disbursements, substandard POS and fee collected by product, principal and "
            "interest collected by DPD bucket and insurance counts, with each quarter's "
            "variance against the previous one (orange: above the tolerable deviation).",
        ),
        (
            "samples",
            "Pick the high-risk LANs to test: at least one from every test with exceptions "
            "(completeness tests aside), then the highest risk scores across branches, with "
            "yellow columns for the result. The count is set in Analytics settings.",
        ),
        (
            "customers",
            "The same for customers: every exception on the customer or their loans, scored "
            "and picked the same way.",
        ),
        (
            "totals",
            "Agree each report's records and main amount, month by month, to the control "
            "totals the team took from the system (report CT).",
        ),
        (
            "profile",
            "Get a bird's-eye view of every column of every file: filled, missing, distinct "
            "values, ranges and totals, to take comfort on completeness.",
        ),
        (
            "signoff",
            "See who prepared and reviewed each test, the review notes raised and cleared, "
            "and the engagement's audit trail.",
        ),
        (
            "config",
            "See the configuration this run used: engagement values, review period, bank "
            "holidays, team and every test parameter with its default and value used.",
        ),
    ]
    for k, text in sheet_help:
        s.append(
            [
                _cell(ws, titles[k], _F_BOLD, border=_BORDER),
                _cell(ws, text, align=_WRAP, border=_BORDER),
                _link(ws, _sheet_ref(titles[k]), "Open"),
            ]
        )
    for slug, t in rep_title.items():
        s.append(
            [
                _cell(ws, t, _F_BOLD, border=_BORDER),
                _cell(
                    ws,
                    f"Exceptions found in the {report_name.get(slug, slug)} file(s), "
                    "with each test's own detail fields. Filter 'Analytics Code'.",
                    align=_WRAP,
                    border=_BORDER,
                ),
                _link(ws, _sheet_ref(t), "Open"),
            ]
        )
    s.append([])
    s.section(f"Full exception lists (CSV, in the folder '{ctx.csv_rel}')", 3)
    csvs = [
        ("exception_register.csv", "Every exception (the Exception register, uncapped)"),
        ("lan_wise_exceptions.csv", "One row per LAN flagged"),
        ("bc_fee_computation.csv", "The BC fee computation by tranche, every row counted"),
        ("month_on_month_branches.csv", "Movement of every branch from month to month"),
        ("bc_fee_each_loan_once.csv", "The BC fee computation with each loan counted once"),
    ]
    csvs.append(
        ("1 By report / 2 By test / 3 Duplicates / 4 Reconciliations",
         "Each test's exceptions with the client records behind them: see the Exception "
         "files sheet for the list")
    )  # fmt: skip
    for name, text in csvs:
        s.append(
            [
                _cell(ws, name, _F_BOLD, border=_BORDER),
                _cell(ws, text, align=_WRAP, border=_BORDER),
                _link(ws, f"{ctx.csv_rel}/{name}", "Open", external=True),
            ]
        )
    s.append([])
    s.section("What the counts mean", 3)
    for label, text in (
        ("Tests with exceptions", "How many tests flagged at least one record (a test "
         "counts once)."),
        ("Exceptions (records)", "How many records the tests flagged in all: one LAN flagged by "
         "three tests is three exceptions."),
        ("Distinct LANs flagged", "How many different loans were flagged by any test (a LAN "
         "counts once, however many tests flagged it)."),
    ):  # fmt: skip
        s.append([_cell(ws, label, _F_BOLD, border=_BORDER), _cell(ws, text, align=_WRAP,
                  border=_BORDER)])  # fmt: skip
    s.append([])
    s.section("Colour key", 3)
    for label, font, fill, text in (
        ("Header", _F_HEAD, _FILL_HEAD, "Column headings"),
        ("Group", _F_BOLD, _FILL_GROUP, "Type of Analytics (program section)"),
        (
            "Input",
            _F_INPUT,
            _FILL_INPUT,
            "For the auditor to fill in (prepared / reviewed by, Team Conclusion)",
        ),
        ("High", _F, _FILL_SEV["High"], "High severity / high risk"),
        ("Medium", _F, _FILL_SEV["Medium"], "Medium severity / medium risk"),
        ("Low", _F, _FILL_SEV["Low"], "Low severity, or reviewed / no exceptions"),
    ):
        s.append([_cell(ws, label, font, fill, border=_BORDER), _cell(ws, text, align=_WRAP)])
    s.append([])
    s.section("Run and settings used for this workbook", 3)
    m = run.manifest
    sc = insights.SCORING
    for label, v in (
        ("Run ID", run.run_id),
        ("Run at", ctx.run_at),
        ("Data as on", m.get("as_on_date")),
        ("Programs", ", ".join(program_name(x) for x in m.get("sheets") or [])),
        ("Code version", m.get("code_version")),
        ("Exported at", ist_text(datetime.now(UTC))),
        ("Client", st.get("client")),
        ("Financial year", f"{st.get('fy_start')} to {st.get('fy_end')}"),
        (
            "Review period",
            f"{st['review'].get('period_start') or st.get('fy_start')} to "
            f"{st['review'].get('period_end') or st.get('fy_end')}",
        ),
        ("Threshold (₹)", st.get("threshold")),
        ("Rows per Excel sheet", ctx.cap),
        (
            "LAN risk score",
            ", ".join(f"{k} {v}" for k, v in sc["severity_points"].items())
            + f" points per exception; {sc['analytic_points']} per test flagged; "
            f"{sc['amount_points_per_lakh']} per lakh at risk (max {sc['amount_points_cap']}); "
            f"{sc['npa_points']} if over 90 DPD; {sc['dpd_points_per_30']} per 30 DPD",
        ),
        (
            "Parameters changed from the defaults",
            ", ".join(f"{k} = {v}" for k, v in (st.get("params") or {}).items()) or "None",
        ),
    ):
        s.append(
            [
                _cell(ws, label, _F_BOLD, _FILL_LABEL, border=_BORDER),
                _cell(ws, v, align=_WRAP, border=_BORDER),
            ]
        )


# --- 2. Summary ----------------------------------------------------------------------------


def _bar(ws, title, first, last, min_col, max_col, anchor, colors, stacked=True, fmt="#,##0"):
    ch = BarChart()
    ch.type = "bar"
    if stacked:
        ch.grouping, ch.overlap = "stacked", 100
    ch.title = title
    ch.height, ch.width = max(9.0, 0.5 * (last - first + 4)), 17
    ch.style, ch.varyColors = 2, False
    ch.add_data(
        Reference(ws, min_col=min_col, max_col=max_col, min_row=first - 1, max_row=last),
        titles_from_data=True,
    )
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    for ser, color in zip(ch.series, colors, strict=False):
        _style_series(ser, color, "bar")
    _style_axes(ch, None, fmt)
    ch.x_axis.scaling.orientation = "maxMin"
    ch.x_axis.tickLblSkip = 1
    ch.legend.position, ch.legend.overlay = "b", False
    ch.title.overlay = False
    ws.add_chart(ch, anchor)
    return int(ch.height / 0.53) + 2  # rows the chart covers (default row 15 pt)


def _summary(wb, title, ctx: Ctx, con, run: RunData, fees) -> None:
    s = Sheet(
        wb,
        title,
        "AW-01",
        "Headline results of the run.",
        [],
        ctx,
        widths=[45, 15, 15, 15, 15, 15, 15, 15, 18, 15, 4],
    )
    ws = s.ws
    rows = check_table(run)
    one = lambda q: con.execute(q).fetchall()[0][0]  # noqa: E731
    k = [
        ("Tests in scope", len(rows)),
        ("Tests run", sum(1 for r in rows if r["run_status"] not in summary._NOT_RUN)),
        (
            "Tests with exceptions (tests that flagged at least one record)",
            sum(1 for r in rows if r["exceptions"]),
        ),
        ("Exceptions (records flagged, all tests)", one("SELECT count(*) FROM _x")),
        ("High severity", one("SELECT count(*) FROM _x WHERE severity = 'High'")),
        ("Open (not yet reviewed)", one("SELECT count(*) FROM _x WHERE status = 'Open'")),
        (
            "Distinct LANs flagged (a LAN counts once)",
            one("SELECT count(DISTINCT lan_key) FROM _x"),
        ),
        ("Amount at risk (₹)", one("SELECT sum(amount_at_risk) FROM _x")),
    ]
    s.section("Headline numbers", 2)
    for label, v in k:
        s.append(
            [
                _cell(ws, label, _F_BOLD, _FILL_LABEL, border=_BORDER),
                _cell(ws, v, fmt=_FMT["amount" if "₹" in label else "int"], border=_BORDER),
            ]
        )
    s.append([])
    s.section("Coverage by Type of Analytics (Done = every test ran and was reviewed)", 9)
    head = ["Program · Type", "Tests", "Run", "No data", "Tests with exceptions",
            "Exceptions (records)", "Open", "Amount at risk", "Status"]  # fmt: skip
    s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER) for h in head])
    first = s.row + 1
    types = summary.by_type(run)
    for t in types:
        s.append(
            [_cell(ws, f"{t['program']} · {t['type']}", border=_BORDER)]
            + [
                _cell(ws, t[c], fmt=_FMT["int"], border=_BORDER)
                for c in ("tests", "run", "no_data", "with_exceptions", "exceptions", "open")
            ]
            + [
                _cell(ws, t["amount_at_risk"], fmt=_FMT["amount"], border=_BORDER),
                _cell(ws, t["status"], fill=_FILL_SEV["Low" if t["status"] == "Done" else
                                                      "Medium"], border=_BORDER),
            ]
        )  # fmt: skip
    last = s.row
    if types:
        s.append(
            [_cell(ws, "Total", _F_BOLD, _FILL_GROUP, border=_BORDER)]
            + [
                _cell(ws, f"=SUM({c}{first}:{c}{last})", _F_BOLD, _FILL_GROUP,
                      _FMT["amount" if c == "H" else "int"], border=_BORDER, formula=True)
                for c in "BCDEFGH"
            ]
        )  # fmt: skip
    s.append([])
    s.section("Exceptions by Type of Analytics and severity", 4)
    s.append(
        [
            _cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER)
            for h in ("Type of Analytics", "High", "Medium", "Low")
        ]
    )
    first = s.row + 1
    grp = con.execute(
        """SELECT coalesce(c.grp, 'Other') AS g, count(*) FILTER (WHERE severity='High'),
                  count(*) FILTER (WHERE severity='Medium'),
                  count(*) FILTER (WHERE severity='Low'), min(c.ord)
           FROM _x x LEFT JOIN _checks c ON c.ref = x.check_ref GROUP BY 1 ORDER BY 5"""
    ).fetchall()
    for g, h, m_, lo, _ in grp:
        s.append(
            [_cell(ws, g, border=_BORDER)]
            + [_cell(ws, v, fmt=_FMT["int"], border=_BORDER) for v in (h, m_, lo)]
        )
    lane = 0  # the first free row in the chart column, so the charts never overlap
    if grp:
        top = max(first - 1, lane)
        lane = top + _bar(ws, "Exceptions by type and severity", first, s.row, 2, 4,
                          f"L{top}", _SEV_COLORS)  # fmt: skip
    s.append([])
    s.section("By fee stream (recomputed vs booked over the review period)", 9)
    head = ["Fee · Stream", "Tests", "Tests with exceptions", "Exceptions (records)", "Open",
            "Recomputed", "Booked", "Difference", "Status"]  # fmt: skip
    s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER) for h in head])
    first = s.row + 1
    for f in fees:
        s.append(
            [_cell(ws, f["stream"], border=_BORDER)]
            + [
                _cell(ws, f[c], fmt=_FMT["int"], border=_BORDER)
                for c in ("tests", "with_exceptions", "exceptions", "open")
            ]
            + [
                _cell(ws, f[c], fmt=_FMT["amount"], border=_BORDER)
                for c in ("recomputed", "booked", "difference")
            ]
            + [_cell(ws, f["status"], fill=_FILL_SEV["Low" if f["status"] == "Done" else
                                                     "Medium"], border=_BORDER)]
        )  # fmt: skip
    if fees and any(f.get("recomputed") is not None for f in fees):
        top = max(first - 1, lane)
        lane = top + _bar(ws, "Fee recomputed vs booked by stream (₹)", first, s.row, 6, 7,
                          f"L{top}", ["1F3864", "F28C38"], stacked=False, fmt="#,##0")  # fmt: skip
    for dim, label in (("branch_code", "branch"), ("product_type", "product")):
        s.append([])
        s.section(f"Exceptions by {label} (top 15)", 5)
        s.append(
            [
                _cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER)
                for h in (
                    label.title(),
                    "Distinct LANs flagged",
                    "Exceptions (records)",
                    "High",
                    "Amount at risk",
                )
            ]
        )
        branch = (
            "coalesce(json_extract_string(x.details, '$.branch_code'), p.branch_code, "
            "CASE WHEN x.entity_type = 'branch' THEN x.entity_id END)"
            if dim == "branch_code"
            else "p.product_type"
        )
        for v in con.execute(
            f"""SELECT coalesce({branch}, '(not linked to a loan)'), count(DISTINCT x.lan_key),
                       count(*), count(*) FILTER (WHERE severity='High'),
                       sum(x.amount_at_risk)
                FROM _x x LEFT JOIN _profile p ON p.lan = x.lan_key
                GROUP BY 1 ORDER BY 3 DESC, 1 LIMIT 15"""
        ).fetchall():
            s.append(
                [_cell(ws, v[0], border=_BORDER)]
                + [_cell(ws, x, fmt=_FMT["int"], border=_BORDER) for x in v[1:4]]
                + [_cell(ws, v[4], fmt=_FMT["amount"], border=_BORDER)]
            )


# --- 3. MIS and Charts: BC fee and portfolio ------------------------------------------------


def _charts(wb, title, ctx: Ctx, con, fee_ok: bool) -> None:
    from openpyxl.chart import DoughnutChart
    from openpyxl.chart.label import DataLabelList
    from openpyxl.chart.series import DataPoint

    from bcfee.reporting import portfolio as pf

    s = Sheet(
        wb,
        title,
        "AW-01C",
        "MIS: BC fee and portfolio charts from the client files and the run. Every chart reads "
        "the table to its left, so it can be copied into a report or re-pointed.",
        [],
        ctx,
        widths=[26, 16, 16, 16, 16, 16, 3] + [10] * 14,
    )
    ws = s.ws

    def num(v):
        try:
            return None if v is None else float(v)
        except (TypeError, ValueError):
            return None

    def block(heading, note, headers, rows, kind="col", stacked=False, pct=False,
              fmts=None, line_cols=(), axis=None, only=None, colors=None,
              axis_fmt=None):  # fmt: skip
        """Write a section, a small table and a styled chart of it to the right.

        ``only`` limits the charted columns (1-based sheet columns); ``line_cols`` go on a
        secondary axis as lines; ``colors`` overrides the palette per series."""
        if not rows:
            return
        s.section(heading, 6)
        if note:
            s.note(note)
        top = s.row + 1
        s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER) for h in headers])
        first = s.row + 1
        for r in rows:
            cells = [_cell(ws, r[0], border=_BORDER)]
            for j, v in enumerate(r[1:], 1):
                f = (fmts or {}).get(j) or ("0.00" if pct else _FMT["amount"])
                cells.append(_cell(ws, v, fmt=f, border=_BORDER))
            s.append(cells)
        last = s.row
        n = len(headers)
        pal = list(colors or _PALETTE)
        cats = Reference(ws, min_col=1, min_row=first, max_row=last)
        if kind == "doughnut":
            ch = DoughnutChart()
            ch.add_data(Reference(ws, min_col=2, min_row=first - 1, max_row=last),
                        titles_from_data=True)  # fmt: skip
            ch.set_categories(cats)
            ser = ch.series[0]
            for k in range(len(rows)):
                pt = DataPoint(idx=k)
                pt.graphicalProperties.solidFill = pal[k % len(pal)]
                pt.graphicalProperties.line.solidFill = "FFFFFF"
                ser.dPt.append(pt)
            ch.dataLabels = DataLabelList()
            ch.dataLabels.showPercent = True
            for flag in ("showVal", "showCatName", "showSerName", "showLeaderLines",
                         "showLegendKey"):  # fmt: skip
                setattr(ch.dataLabels, flag, False)
            ch.holeSize = 60
            ch.legend.position = "r"
        else:
            ch = LineChart() if kind == "line" else BarChart()
            if kind in ("col", "bar"):
                ch.type = "bar" if kind == "bar" else "col"
                ch.gapWidth = 50
                if stacked:
                    ch.grouping, ch.overlap = ("percentStacked" if pct else "stacked"), 100
            cols = [c for c in (only or range(2, n + 1)) if c not in line_cols]
            for c in cols:
                ch.add_data(Reference(ws, min_col=c, min_row=first - 1, max_row=last),
                            titles_from_data=True)  # fmt: skip
            ch.set_categories(cats)
            for k, ser in enumerate(ch.series):
                _style_series(ser, pal[k % len(pal)], kind)
            ch.varyColors = False
            _style_axes(ch, axis, axis_fmt or ("0%" if stacked and pct else None))
            if line_cols:
                ln = LineChart()
                for c in line_cols:
                    ln.add_data(Reference(ws, min_col=c, min_row=first - 1, max_row=last),
                                titles_from_data=True)  # fmt: skip
                for k, ser in enumerate(ln.series):
                    _style_series(ser, _ACCENTS[k % len(_ACCENTS)], "line")
                ln.varyColors = False
                ln.y_axis.axId = 200
                ln.y_axis.crosses = "max"
                ln.y_axis.majorGridlines = None
                ln.y_axis.delete = False
                ch += ln
            if kind == "bar":
                ch.x_axis.scaling.orientation = "maxMin"  # first row at the top
                ch.x_axis.tickLblSkip = 1
            if len(ch.series) + len(line_cols) <= 1:
                ch.legend = None
            else:
                ch.legend.position = "b"
                ch.legend.overlay = False
        ch.title = heading.split(". ", 1)[-1]
        ch.title.overlay = False
        ch.style = 2
        ch.height, ch.width = 9.5, 17
        ws.add_chart(ch, f"H{top}")
        while s.row < top + _CHART_ROWS - 2:
            s.append([])
        s.append([])

    cr = 1e5  # amounts in lakh keep the axes readable
    lab = lambda d: pd.Timestamp(d).strftime("%b %y")  # noqa: E731

    s.section("BC FEE", 6)
    s.append([])
    if fee_ok:
        fc = pf.fee_comparison(con)
        if not fc.empty:
            by_m = fc.groupby("month", sort=True)[["recomputed", "booked"]].sum(min_count=1)
            block(
                "1. BC fee recomputed vs booked by month (₹ lakh)",
                "All streams F1 to F9. Booked is blank for months without a booking.",
                ["Month", "Recomputed", "Booked", "Difference"],
                [[lab(m_), round((num(r.recomputed) or 0) / cr, 2),
                  None if pd.isna(r.booked) else round(r.booked / cr, 2),
                  None if pd.isna(r.booked) else round((r.booked - (r.recomputed or 0)) / cr, 2)]
                 for m_, r in by_m.iterrows()],
                fmts={1: "#,##0.00", 2: "#,##0.00", 3: "#,##0.00"}, only=(2, 3),
                colors=["1F3864", "F28C38"],
            )  # fmt: skip
            st = fc.groupby(["fee_code", "stream"], sort=True)[["recomputed", "booked"]].sum()
            block(
                "2. BC fee by stream, all months (₹ lakh)",
                None,
                ["Stream", "Recomputed", "Booked"],
                [[name, round((num(r.recomputed) or 0) / cr, 2),
                  round((num(r.booked) or 0) / cr, 2)] for (_code, name), r in st.iterrows()],
                kind="bar", fmts={1: "#,##0.00", 2: "#,##0.00"}, colors=["1F3864", "F28C38"],
            )  # fmt: skip
    else:
        s.note("No fee ledger or portfolio loaded: the fee charts need them.")
        s.append([])

    s.section("PORTFOLIO", 6)
    s.append([])
    try:
        aum = pf.aum_trend(con)
        dpd = pf.dpd_mix(con)
        npa = pf.npa_trend(con)
    except Exception:  # noqa: BLE001 - no portfolio loaded
        aum = dpd = npa = pd.DataFrame()
    if aum.empty:
        s.note("No portfolio loaded: the portfolio charts need the portfolio report.")
    else:
        months = sorted(set(aum.month))
        prods = list(aum.groupby("product").avg_std_aum.sum().sort_values(ascending=False).index)
        pv = {(m_, p): v for m_, p, v in zip(aum.month, aum["product"], aum.avg_std_aum,
                                                strict=True)}  # fmt: skip
        block(
            "3. Average Standard AUM by product (₹ lakh)",
            "The F1 / F3 / F7 fee base, by month; stacked by product.",
            ["Month", *prods],
            [[lab(m_), *[round((pv.get((m_, p)) or 0) / cr, 2) for p in prods]]
             for m_ in months],
            stacked=True, fmts={j: "#,##0.00" for j in range(1, len(prods) + 1)},
        )  # fmt: skip
        last = aum[aum.month == months[-1]].sort_values("closing_pos", ascending=False)
        block(
            "4. Product mix (share of closing POS)",
            f"Latest month {lab(months[-1])}.",
            ["Product", "POS (₹ lakh)"],
            [[r["product"], round((r["closing_pos"] or 0) / cr, 2)]
             for r in last.to_dict(orient="records")],
            kind="doughnut", fmts={1: "#,##0.00"},
        )  # fmt: skip
        by_m = aum.groupby("month").loans.sum()
        block(
            "5. Loans on the book by month",
            None,
            ["Month", "Loans"],
            [[lab(m_), int(v)] for m_, v in by_m.items()],
            fmts={1: "#,##0"}, colors=["7C5CFF"],
        )  # fmt: skip
    if not dpd.empty:
        lt = dpd[dpd.month == dpd.month.max()].sort_values("order")
        block(
            "6. Principal outstanding by days past due (₹ lakh)",
            f"Latest month {lab(dpd.month.max())}; loans on the right axis.",
            ["DPD bucket", "POS (₹ lakh)", "Loans"],
            [[r["bucket"], round(r["pos"] / cr, 2), r["loans"]]
             for r in lt.to_dict(orient="records")],
            fmts={1: "#,##0.00", 2: "#,##0"}, line_cols=(3,),
        )  # fmt: skip
        g = dpd.groupby("month")
        block(
            "7. 90+ DPD % of POS by month",
            "The ratio behind the performance fee slabs.",
            ["Month", "90+ DPD %"],
            [[lab(m_), float(x[x["order"] >= 4].pos.sum() * 100 / (x.pos.sum() or 1))]
             for m_, x in g],
            kind="line", pct=True, colors=["E04F5F"],
        )  # fmt: skip
    if not npa.empty:
        prods = sorted(set(npa["product"]))
        nv = {(m_, p): v for m_, p, v in zip(npa.month, npa["product"], npa.npa_pct,
                                                strict=True)}  # fmt: skip
        block(
            "8. 90+ DPD % by product",
            None,
            ["Month", *prods],
            [[lab(m_), *[num(nv.get((m_, p))) for p in prods]]
             for m_ in sorted(set(npa.month))],
            kind="line", pct=True,
        )  # fmt: skip
    try:
        c90 = pf.collections_90(con)
    except Exception:  # noqa: BLE001
        c90 = pd.DataFrame()
    if not c90.empty:
        cm = c90.groupby("month")[["amount", "receipts"]].sum()
        block(
            "9. Collections on loans over 90 DPD (₹ lakh)",
            "The F2 fee base; receipts on the right axis.",
            ["Month", "Collected (₹ lakh)", "Receipts"],
            [[lab(m_), round(r.amount / cr, 2), int(r.receipts)] for m_, r in cm.iterrows()],
            fmts={1: "#,##0.00", 2: "#,##0"}, line_cols=(3,), colors=["2BB3C0"],
        )  # fmt: skip
    try:
        cr_ = pf.complaint_rate(con)
    except Exception:  # noqa: BLE001
        cr_ = pd.DataFrame()
    if not cr_.empty:
        block(
            "10. Complaints as % of customers by quarter",
            "The F9 clawback slab is read off this rate.",
            ["Quarter", "Complaints %", "Complaints"],
            [[str(r["quarter"])[:10], num(r["complaints_pct"]), int(r["complaints"] or 0)]
             for r in cr_.to_dict(orient="records")],
            fmts={1: "0.00", 2: "#,##0"}, line_cols=(3,), colors=["E04F5F"],
        )  # fmt: skip

    s.section("AUDIT RISK", 6)
    s.append([])
    grp = con.execute(
        """SELECT coalesce(c.grp, 'Other'), count(*) FILTER (WHERE severity='High'),
                  count(*) FILTER (WHERE severity='Medium'),
                  count(*) FILTER (WHERE severity='Low'), sum(amount_at_risk), min(c.ord)
           FROM _x x LEFT JOIN _checks c ON c.ref = x.check_ref GROUP BY 1 ORDER BY 6"""
    ).fetchall()
    block(
        "11. Exceptions by Type of Analytics and severity",
        "Latest run, in program order.",
        ["Type of Analytics", "High", "Medium", "Low"],
        [[g[0], g[1], g[2], g[3]] for g in grp],
        kind="bar", stacked=True, fmts={1: "#,##0", 2: "#,##0", 3: "#,##0"},
        colors=_SEV_COLORS,
    )  # fmt: skip
    block(
        "12. Amount at risk by Type of Analytics (₹ lakh)",
        None,
        ["Type of Analytics", "Amount at risk (₹ lakh)"],
        [[g[0], round((num(g[4]) or 0) / cr, 2)] for g in grp],
        kind="bar", fmts={1: "#,##0.00"}, colors=["E04F5F"],
    )  # fmt: skip
    top = con.execute(
        """SELECT x.check_ref || ' ' || coalesce(any_value(c.title), ''),
                  count(*) FILTER (WHERE severity='High'),
                  count(*) FILTER (WHERE severity='Medium'),
                  count(*) FILTER (WHERE severity='Low'), count(*) AS n
           FROM _x x LEFT JOIN _checks c ON c.ref = x.check_ref
           GROUP BY x.check_ref ORDER BY n DESC, x.check_ref LIMIT 15"""
    ).fetchall()
    block(
        "13. Tests with the most exceptions",
        None,
        ["Test", "High", "Medium", "Low"],
        [list(t[:4]) for t in top],
        kind="bar", stacked=True, fmts={1: "#,##0", 2: "#,##0", 3: "#,##0"}, colors=_SEV_COLORS,
    )  # fmt: skip
    for i, (expr, label) in enumerate(
        (
            ("coalesce(json_extract_string(x.details, '$.branch_code'), p.branch_code, "
             "CASE WHEN x.entity_type = 'branch' THEN x.entity_id END)", "branch"),
            ("p.product_type", "product"),
        ),
        14,
    ):  # fmt: skip
        data = con.execute(
            f"""SELECT {expr} AS k, count(*), count(*) FILTER (WHERE severity='High'),
                       count(DISTINCT x.lan_key)
                FROM _x x LEFT JOIN _profile p ON p.lan = x.lan_key
                WHERE k IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 15"""
        ).fetchall()
        block(
            f"{i}. Exceptions by {label}",
            None,
            [label.title(), "Exceptions (records)", "of which High", "Distinct LANs flagged"],
            [list(d) for d in data],
            kind="bar", fmts={1: "#,##0", 2: "#,##0", 3: "#,##0"}, only=(2, 3),
            colors=["1F3864", "E04F5F"],
        )  # fmt: skip


# --- 3b. Month on month ---------------------------------------------------------------------


def _month_on_month(wb, title, ctx: Ctx, con) -> None:
    from bcfee.reporting import month_on_month as mom

    s = Sheet(
        wb,
        title,
        "AW-01D",
        "How the portfolio and the BC fee moved from one monthly Portfolio file to the next.",
        [],
        ctx,
        widths=[24, 20] + [17] * 10,
    )
    if not _has(con, "v_moves"):
        s.note("No portfolio file loaded.")
        return
    months = mom.months(con)
    if len(months) < 2:
        s.note(
            "Only one month is loaded, so there is nothing to compare yet. Load the Portfolio "
            "file of at least one more month."
        )
    else:
        s.note("Movement of every branch: " + f"{ctx.csv_rel}/month_on_month_branches.csv.")
    formats = {"int": "#,##0", "amount": "#,##0", "num": "#,##0.00"}
    ws = s.ws
    for t in mom.tables(con):
        s.section(t.title.upper(), len(t.cols))
        s.note(t.note)
        s.append([_cell(ws, h, _F_BOLD, _FILL_LABEL, align=_WRAP, border=_BORDER)
                  for h, _ in t.cols])  # fmt: skip
        for row in t.rows:
            s.append(
                [
                    _cell(
                        ws,
                        f"{v:%b %Y}" if kind == "month" and v else _clean(v),
                        fmt=formats.get(kind),
                        border=_BORDER,
                    )
                    for (_, kind), v in zip(t.cols, row, strict=True)
                ]
            )
        s.append([])
    if len(months) > 1:
        cols = [Col(h, str(i), "text") for i, (h, _) in enumerate(mom.BRANCH_COLS)]
        out = _CsvOut(ctx.csv_dir / "month_on_month_branches.csv", cols)
        try:
            for row in mom.branches(con):
                out.write({str(i): _clean(v) for i, v in enumerate(row)})
        finally:
            out.close()


# --- 4. Basic Analytics / Fraud Risk Analytics program sheets ---------------------------

_PROGRAM_COLS = [
    Col("Analytics Code", "ref"),
    Col("Types of Analytics", "group", "text"),
    Col("Intended for which BC Fee test", "fee_tests", "text"),
    Col("Risk", "risk", "text"),
    Col("Subheader", "title", "text"),
    Col("Analytical Procedure", "procedure", "text"),
    Col("Reports used", "reports", "text"),
    Col("Columns Used", "columns", "text"),
    Col("Assertion", "assertions"),
    Col("Core/Non Core", "priority"),
    Col("Status", "status"),
    Col("Total population", "population", "int"),
    Col("Exception Count", "exceptions", "int"),
    Col("Sample Size", "sample_size", "int"),
    Col("Team Conclusion", "conclusion", "text"),
    Col("High", "high", "int"),
    Col("Medium", "medium", "int"),
    Col("Low", "low", "int"),
    Col("Open", "open", "int"),
    Col("Amount at Risk", "amount_at_risk", "amount"),
    Col("See exceptions", "link"),
    Col("Full list (CSV)", "csv"),
    Col("Parameters Used", "parameters", "text"),
    Col("Run Note", "message", "text"),
    Col("Prepared by / date", "prepared", "text"),
    Col("Reviewed by / date", "reviewed", "text"),
    Col("Open review notes", "open_notes", "int"),
]
_I = {c.key: i for i, c in enumerate(_PROGRAM_COLS)}


def _params_text(p: Any) -> str | None:
    if p in ("{}", None, ""):
        return None
    try:
        return ", ".join(f"{k} = {v}" for k, v in json.loads(p).items() if v is not None) or None
    except (TypeError, ValueError):
        return str(p)


def _program(wb, title, sheet, ctx: Ctx, rows, con, rep_title, register, so) -> None:
    name = program_name(sheet)
    s = Sheet(
        wb,
        title,
        "BA" if sheet == "A4A" else "FRA",
        f"{name} program with the results of this run, in program order.",
        _PROGRAM_COLS,
        ctx,
        freeze_col="B",
    )
    ws = s.ws
    first_report = dict(
        con.execute("SELECT check_ref, min(source_report) FROM _x GROUP BY 1").fetchall()
    )
    group = None
    for r in rows:
        if r["group"] != group:
            group = r["group"]
            s.group(group or "Other")
        rec = dict(r)
        sign = (so or {}).get(r["ref"]) or {}
        rec["prepared"] = _signed(sign.get("preparer"))
        rec["reviewed"] = _signed(sign.get("reviewer"))
        rec["open_notes"] = sign.get("open_notes") or None
        rec["parameters"] = _params_text(rec.get("parameters"))
        cells = [_value_cell(ws, c, rec.get(c.key)) for c in _PROGRAM_COLS]
        rep = first_report.get(r["ref"])
        if r["exceptions"] and rep:
            cells[_I["link"]] = _link(ws, _sheet_ref(rep_title.get(rep, register)), "Open sheet")
            f = ctx.files.get(r["ref"])
            if f is not None:
                rel = f.path.relative_to(ctx.csv_dir).as_posix()
                cells[_I["csv"]] = _link(ws, f"{ctx.csv_rel}/{rel}", "Open file", external=True)
        cells[_I["conclusion"]] = _cell(
            ws, rec.get("conclusion") or None, _F_INPUT, _FILL_INPUT, align=_TOP, border=_BORDER
        )
        s.append(cells)
    s.filter()


# --- 5. Exception register -----------------------------------------------------------------


def _record_cols(con, where: str = "TRUE") -> list[Col]:
    """One column per standard record name present (other than the LAN, which is in the
    loan's terms): ``receipt_id``, ``branch_code`` ..."""
    types = [
        r[0]
        for r in con.execute(
            f"SELECT DISTINCT entity_type FROM _x WHERE {where} AND entity_type <> 'lan' ORDER BY 1"
        ).fetchall()
    ]
    seen, out = set(), []
    for t in types:
        c = insights.entity_column(t)
        if c not in seen and c != "lan":
            seen.add(c)
            c = c.replace(" | ", " + ")
            out.append(Col(c, f"rec:{c}"))
    return out


_PROFILE = [
    Col(
        h,
        k,
        {
            "disbursement_date": "date",
            "disbursement_amount": "amount",
            "closing_pos": "amount",
            "dpd": "int",
        }.get(k, "code"),
    )
    for k, h in insights.PROFILE_COLUMNS
]


def _exc_query(where: str = "TRUE", extra: str = "") -> str:
    prof = ", ".join(f"p.{k} AS {k}" for k, _ in insights.PROFILE_COLUMNS if k != "lan")
    return f"""
        SELECT x.check_ref, c.title, c.ord, x.entity_type, x.entity_id, x.severity,
               x.amount_at_risk, x.expected, x.actual, x.difference, x.details,
               json_extract_string(x.details, '$.reason') AS reason, x.as_on_date,
               x.source_report, x.source_load_id, x.source_row_no,
               coalesce(x.status, 'Open') AS disposition,
               x.reviewer, x.comment, x.lan_key AS lan, {prof} {extra}
        FROM _x x LEFT JOIN _checks c ON c.ref = x.check_ref
        LEFT JOIN _profile p ON p.lan = x.lan_key
        WHERE {where}
        ORDER BY coalesce(c.ord, 1e9), CASE x.severity WHEN 'High' THEN 0 WHEN 'Medium' THEN 1
                 ELSE 2 END, x.amount_at_risk DESC NULLS LAST, x.entity_id, x.xid"""


def _prep(r: dict, files: dict, report_name: dict | None = None) -> dict:
    r["finding"] = insights.finding_text(
        r.get("reason"), r.get("expected"), r.get("actual"), r.get("details")
    )
    r["source_file"] = files.get(r.get("source_load_id"))
    key = insights.entity_column(r.get("entity_type")).replace(" | ", " + ")
    r["key_column"] = key
    r[f"rec:{key}"] = r.get("entity_id")
    try:
        d = json.loads(r.get("details") or "{}")
    except ValueError:
        d = {}
    shown = {"reason", "lan"} | {k for k, _ in insights.PROFILE_COLUMNS}
    r["other_details"] = (
        "; ".join(f"{k}: {v}" for k, v in d.items() if k not in shown and v not in (None, ""))[
            :1000
        ]
        or None
    )
    if report_name is not None:
        r["source_report"] = report_name.get(r.get("source_report"), r.get("source_report"))
    return r


_TAIL = [
    Col("Amount at risk", "amount_at_risk", "amount"),
    Col("Expected", "expected", "num"),
    Col("Actual", "actual", "num"),
    Col("Difference", "difference", "amount"),
    Col("As on", "as_on_date", "date"),
    Col("Source report", "source_report"),
    Col("Source file", "source_file", "text"),
    Col("Source row", "source_row_no", "int"),
    Col("Disposition", "disposition"),
    Col("Reviewer", "reviewer"),
    Col("Comment", "comment", "text"),
]


def _per_test(counts: list[int], room: int) -> int:
    """The most rows each test may show so that all tests together fit in ``room`` rows."""
    left = sorted(counts)
    while left and left[0] * len(left) <= room:
        room -= left.pop(0)
    return max(1, room // len(left)) if left else max(counts, default=0)


def _register(wb, title, ctx: Ctx, con, files, progress=lambda part: None) -> None:
    rep_names = {r.slug: r.name for r in load_dictionary().reports}
    cols = [
        Col("S.No", "sno", "int"),
        Col("Analytics Code", "check_ref"),
        Col("Subheader", "title", "text"),
        Col("What was found", "finding", "text"),
        Col("Severity", "severity"),
        Col("Record key (standard column)", "key_column"),
        Col("Record key value", "entity_id"),
        *_PROFILE,
        Col("Other details", "other_details", "text"),
        *_TAIL,
    ]
    s = Sheet(
        wb,
        title,
        "AW-03",
        "Every exception in plain words, with the loan's terms and the review decision.",
        cols,
        ctx,
        freeze_col="C",
    )
    counts = [n for (n,) in con.execute("SELECT count(*) FROM _x GROUP BY check_ref").fetchall()]
    total, room = sum(counts), min(ctx.cap, REGISTER_ROWS)
    each = _per_test(counts, room)
    out = _CsvOut(ctx.csv_dir / "exception_register.csv", cols)
    if total > room:
        s.note(
            f"Showing {min(room, sum(min(n, each) for n in counts)):,} of {total:,} rows: the most "
            f"severe and largest of each test (up to {each:,} a test). The full list is in "
            f"{ctx.csv_rel}/exception_register.csv."
        )
    test, nth, shown = None, 0, 0
    try:
        for i, rec in enumerate(_batches(con, _exc_query()), 1):
            rec["sno"] = i
            _prep(rec, files, rep_names)
            out.write(rec)
            nth = nth + 1 if rec["check_ref"] == test else 1
            test = rec["check_ref"]
            if nth <= each and shown < room:
                s.record(rec)
                shown += 1
            if i % 20_000 == 0:
                progress(i / total)
    finally:
        out.close()
    s.filter()


# --- 5b. Exception files (index) ------------------------------------------------------------


def _xfiles_sheet(wb, title, ctx: Ctx, xfiles) -> None:
    cols = [
        Col("Folder", "folder"),
        Col("File", "name", "text"),
        Col("What it holds", "what", "text"),
        Col("Analytics Codes", "refs", "text"),
        Col("Rows", "rows", "int"),
        Col("High severity exceptions", "high", "int"),
        Col("Open", "link"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-03F",
        "Every exception file written beside this workbook, with the client records behind "
        "the exceptions.",
        cols,
        ctx,
        freeze_col="C",
    )
    ws = s.ws
    s.note(
        "Each row of a file is an exception with the record it flagged: account number, the "
        "date that places it in the period, customer name and ID, branch, product, agent, "
        "then every other column of that record and the test's own details."
    )
    for f in sorted(xfiles, key=lambda f: (f.folder, f.name)):
        rel = f.path.relative_to(ctx.csv_dir).as_posix()
        rec = {"folder": f.folder, "name": f.path.name, "what": f.what,
               "refs": ", ".join(f.refs), "rows": f.rows, "high": f.high}  # fmt: skip
        cells = [_value_cell(ws, c, rec.get(c.key)) for c in cols[:-1]]
        cells.append(_link(ws, f"{ctx.csv_rel}/{rel}", "Open", external=True))
        s.append(cells)
    if not xfiles:
        s.note("No exceptions in this run.")
    s.filter()


# --- 6. LAN-wise ---------------------------------------------------------------------------


def _lanwise(ctx: Ctx, con, progress=lambda part: None) -> None:
    """One row per LAN flagged, in CSV only (the register has the same exceptions; a sheet
    would only make the workbook larger)."""
    cols = [
        *_PROFILE,
        Col("Exceptions", "exceptions", "int"),
        Col("High", "high", "int"),
        Col("Medium", "medium", "int"),
        Col("Low", "low", "int"),
        Col("Tests flagged", "analytics", "int"),
        Col("Analytics Codes", "refs", "text"),
        Col("What was found", "findings", "text"),
        Col("Amount at risk", "amount_at_risk", "amount"),
        Col("Risk score", "risk_score", "num"),
        Col("Risk rating", "risk_rating"),
    ]
    # In parts, highest score first: the findings of lakhs of loans do not fit in memory at once.
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _ranked AS SELECT lan, "
        "row_number() OVER (ORDER BY risk_score DESC, lan) AS rank FROM _lan_risk"
    ).fetchall()
    total = con.execute("SELECT count(*) FROM _ranked").fetchall()[0][0]
    out = _CsvOut(ctx.csv_dir / "lan_wise_exceptions.csv", cols)
    try:
        for i in range(0, total, insights.SCORE_PART):
            progress(i / total)
            part = f"SELECT * FROM _ranked WHERE rank > {i} AND rank <= {i + insights.SCORE_PART}"
            q = f"""
                WITH k AS ({part}),
                f AS (
                  SELECT x.lan_key AS lan,
                         string_agg(x.check_ref || ' ' || coalesce(c.title, '') || ' ('
                                    || x.severity || ')' || coalesce(
                                      ': ' || json_extract_string(x.details, '$.reason'), ''),
                                    '; ' ORDER BY c.ord, x.xid) AS findings
                  FROM _x x JOIN k ON k.lan = x.lan_key
                  LEFT JOIN _checks c ON c.ref = x.check_ref GROUP BY x.lan_key)
                SELECT r.*, f.findings FROM _lan_risk r JOIN f USING (lan) JOIN k USING (lan)
                ORDER BY k.rank"""
            for r in _batches(con, q):
                out.write(r)
    finally:
        out.close()


# --- 7. BC fee schedule --------------------------------------------------------------------


def _fee_schedule(wb, title, ctx: Ctx, con, fees, fee_ok, start, end) -> None:
    cols = [
        Col("Fee", "fee_code"),
        Col("Stream", "stream", "text"),
        Col("Tests", "tests", "int"),
        Col("Run", "run", "int"),
        Col("Tests with exceptions", "with_exceptions", "int"),
        Col("Exceptions", "exceptions", "int"),
        Col("Open", "open", "int"),
        Col("Recomputed", "recomputed", "amount"),
        Col("Booked", "booked", "amount"),
        Col("Difference (booked - recomputed)", "difference", "amount"),
        Col("Recomputed, each loan once", "recomputed_once", "amount"),
        Col("Fee on extra rows", "dup_fee", "amount"),
        Col("Duplicate description", "dup_note", "text"),
        Col("Loans repeated", "dup_loans", "int"),
        Col("Extra rows", "dup_rows", "int"),
        Col("Closing POS of extra rows", "dup_pos", "amount"),
        Col("Status", "status"),
        Col("Tests (Analytics Codes)", "tests_list", "text"),
        Col("Agreed to (BC invoice / GL)", "agrees", "text"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-05",
        f"BC fee per stream F1 to F9, recomputed vs booked for {start} to {end}, with the "
        "tests written for each stream.",
        cols,
        ctx,
        freeze_col="C",
    )
    ws = s.ws
    first = s.row + 1
    for f in fees:
        rec = dict(f, status=f.get("status"), agrees=None)
        s.record(rec, {"agrees": _FILL_INPUT})
    last = s.row
    if fees:
        s.append(
            [_cell(ws, "Total", _F_BOLD, _FILL_GROUP, border=_BORDER)]
            + [_cell(ws, None, fill=_FILL_GROUP, border=_BORDER) for _ in range(6)]
            + [
                _cell(ws, f"=SUM({c}{first}:{c}{last})", _F_BOLD, _FILL_GROUP, _FMT["amount"],
                      border=_BORDER, formula=True)
                for c in "HIJKL"
            ]
        )  # fmt: skip
    s.append([])
    s.section("Fee recomputation by month and stream", len(cols))
    if not fee_ok:
        s.note("No fee ledger or portfolio loaded: the recomputation needs them.")
        return
    from bcfee.reporting.portfolio import fee_comparison

    df = _in_period(fee_comparison(con), start, end)
    s.note(
        "Months of the review period only: the opening tape before it (used for the first "
        "month's average AUM) earns no fee in this period."
    )
    s.note(DUPLICATES_NOTE)
    if _has(con, "v_std_aum"):
        n, pos = con.execute(
            "SELECT sum(loans), sum(closing_total) FROM v_std_aum "
            "WHERE base_rate_pct(product_type) IS NULL AND month BETWEEN ? AND ?", [start, end]
        ).fetchall()[0]  # fmt: skip
        if n:
            s.note(
                f"{n:,} Portfolio rows (closing POS Rs {pos:,.2f}) are not in the fee: their "
                "business vertical is not mapped to MFI, BMS, BSS or OTHER. Map it in "
                "Column mapping > Map categories, then run the tests and export again."
            )
    head = ["Month", "Fee", "Stream", "Recomputed", "Booked", "Difference (booked - recomputed)",
            "Recomputed, each loan once", "Fee on extra rows", "Loans repeated", "Extra rows",
            "Closing POS of extra rows", "Duplicate description"]  # fmt: skip
    s.append([_cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER) for h in head])
    for r in df.itertuples():
        s.append(
            [
                _cell(ws, r.month, fmt=_FMT["date"], border=_BORDER),
                _cell(ws, r.fee_code, border=_BORDER),
                _cell(ws, r.stream, border=_BORDER),
            ]
            + [
                _cell(ws, v, fmt=_FMT["amount"], border=_BORDER)
                for v in (r.recomputed, r.booked, r.difference, r.recomputed_once, r.dup_fee)
            ]
            + [_cell(ws, v, fmt=_FMT["int"], border=_BORDER) for v in (r.dup_loans, r.dup_rows)]
            + [
                _cell(ws, r.dup_pos, fmt=_FMT["amount"], border=_BORDER),
                _cell(ws, r.dup_note, border=_BORDER),
            ]
        )


# --- 7b. BC fee computation by tranche ------------------------------------------------------

#: Column, header, kind; ``None`` kind = a formula built in ``_fee_computation``.
_TRANCHE_COLS = [
    Col("Month", "month", "date"),
    Col("Product", "product_type"),
    Col("Branch", "branch_code"),
    Col("Disbursement month (tranche)", "disb_month"),
    Col("Loans", "loans", "int"),
    Col("Total loan amount", "disbursed", "amount"),
    Col("Standard POS, previous month", "opening_std", "amount"),
    Col("Standard POS, this month", "closing_std", "amount"),
    Col("Average Standard AUM (ANR)", "avg_std", "amount"),
    Col("GNPA POS on book", "gnpa_pos", "amount"),
    Col("Written-off POS", "wo_pos", "amount"),
    Col("90+ DPD POS (incl. written off)", "pos_90", "amount"),
    Col("90+ DPD % of disbursement", "dpd90_pct", "pct"),
    Col("Base rate % p.a.", "base_pct", "pct"),
    Col("Days", "days", "int"),
    Col("Base fee", "base_fee", "amount"),
    Col("Performance fee % p.a.", "perf_pct", "pct"),
    Col("Performance fee", "perf_fee", "amount"),
    Col("Total BC fee", "total_fee", "amount"),
]
_DUPLICATE_COLS = [
    Col("Duplicate description", "dup_note", "text"),
    Col("Loans repeated", "dup_loans", "int"),
    Col("Extra rows", "dup_rows", "int"),
    Col("Closing POS of extra rows", "dup_pos", "amount"),
    Col("Fee on extra rows", "dup_fee", "amount"),
]
#: Shown while the disbursed amount of each tranche can only come from the Portfolio file.
NO_REGISTER_NOTE = (
    "Disbursed amounts are taken from the Portfolio file, as no Disbursement register is loaded. "
    "Loans repaid in full before the first month loaded are not in that file, so the disbursed "
    "amount of older tranches is too low, their 90+DPD % too high and their performance fee may "
    "be too low."
)

DUPLICATES_NOTE = (
    "Every row of the Portfolio file is counted. Where a loan's whole row is repeated exactly, "
    "the description, count and amount of the extra rows are shown; 'each loan once' leaves the "
    "extra rows out. Repeats that differ in any column count in both versions (see DCI-02)."
)
# Formula per key, with {r} for the row (columns as in _TRANCHE_COLS: A Month ... S Total).
_TRANCHE_FORMULAS = {
    "avg_std": "=ROUND(AVERAGE(G{r},H{r}),2)",
    "pos_90": "=J{r}+K{r}",
    "dpd90_pct": "=IF(F{r}=0,0,L{r}/F{r}*100)",
    "base_fee": "=ROUND(I{r}*N{r}/100*O{r}/365,2)",
    "perf_fee": "=ROUND(I{r}*Q{r}/100*O{r}/365,2)",
    "total_fee": "=P{r}+R{r}",
}


def _in_period(df, start, end):
    """Rows of ``df`` whose ``month`` falls in the review period."""
    if df is None or df.empty or "month" not in df.columns:
        return df
    m = pd.to_datetime(df["month"], errors="coerce").dt.date
    s, e = (pd.Timestamp(x).date() if x else None for x in (_d(start), _d(end)))
    keep = m.map(lambda x: pd.isna(x) or ((not s or x >= s) and (not e or x <= e)))
    return df[keep.astype(bool)]


def _fee_computation(wb, title, ctx: Ctx, con, start=None, end=None, once=False) -> None:
    """The BC fee by tranche (branch x disbursement month), as in the client's fee
    computation: average Standard AUM, 90+ DPD % and slab, base and performance fee."""
    cols = _TRANCHE_COLS if once else _TRANCHE_COLS + _DUPLICATE_COLS
    csv_name = "bc_fee_each_loan_once.csv" if once else "bc_fee_computation.csv"
    s = Sheet(
        wb,
        title,
        "AW-06.1" if once else "AW-06",
        "Base and performance fee per tranche (a branch's loans disbursed in one month) on "
        "the average Standard AUM; NPA and written-off loans earn no fee. "
        + ("Each loan is counted once." if once else "Every row of the file is counted."),
        cols,
        ctx,
        freeze_col="E",
    )
    from bcfee.reporting.portfolio import fee_by_tranche

    df = fee_by_tranche(con, once=once) if _has(con, "v_fee_tranche") else None
    if df is not None:
        df = _in_period(df, start, end)
    total = 0 if df is None else len(df)
    if not total:
        s.note("No portfolio or disbursement file loaded: the computation needs reports 1 and 2.")
        return
    if not con.execute("SELECT 1 FROM silver_disbursements LIMIT 1").fetchall():
        s.note(NO_REGISTER_NOTE)
    s.note(
        "Average Standard AUM = (Standard POS previous month + this month) / 2; the first "
        "month uses this month's. 90+ DPD % = (GNPA POS + written-off POS) / total loan "
        "amount, which sets the Table I slab. Base fee = Avg Std AUM x base rate x days / "
        "365; performance fee = Avg Std AUM x slab % x days / 365 (MFI, BMS, BSS)."
    )
    s.note(
        "The extra copies of rows repeated exactly in the Portfolio file are left out here; "
        "the BC fee computation sheet counts them."
        if once
        else DUPLICATES_NOTE
    )
    if total > ctx.cap:
        s.note(
            f"Showing the first {ctx.cap:,} of {total:,} rows. The full list is in "
            f"{ctx.csv_rel}/{csv_name}."
        )
    out = _CsvOut(ctx.csv_dir / csv_name, cols)
    try:
        s.table(con, df, out, ctx.cap, _TRANCHE_FORMULAS)
    finally:
        out.close()
    s.filter()


# --- 7b2. Input reports (Master Reco layout) -----------------------------------------------

_F_DEV = PatternFill("solid", fgColor="F4B183")


def _input_reports(wb, title, ctx: Ctx, con, st: dict) -> None:
    """The input reports by month and quarter, product-wise, in lakh, with quarter totals
    and variances as formulas; variances above the tolerable deviation in orange."""
    from bcfee.reporting import reco

    r = reco.build(con)
    qs = reco.quarters(r.months, st["fy_start"])
    tol = float((st.get("workbook") or {}).get("tolerable_deviation_pct") or 0)
    # columns: A label, then per quarter its months, the quarter, and (after the first)
    # the variance value and %
    layout: list[tuple[str, Any]] = []  # (kind, payload) per column from B
    for i, (label, ms) in enumerate(qs):
        layout += [("m", m) for m in ms] + [("q", (label, i))]
        if i:
            layout += [("vv", i), ("vp", i)]
    s = Sheet(
        wb,
        title,
        "AW-09",
        "The input reports summarised by month and quarter (Master Reco layout), with each "
        "quarter's variance against the one before.",
        [],
        ctx,
        widths=[42] + [14] * len(layout),
    )
    ws = s.ws
    team = st.get("team") or {}
    for a, b in (
        (st.get("client"), team.get("firm")),
        (", ".join(q for q, _ in qs) or "-", "Business Correspondent"),
        (st.get("period"), "Rs in Lakhs"),
    ):
        s.append([_cell(ws, a, _F_BOLD), _cell(ws, None), _cell(ws, b, _F_BOLD)])
    s.append(
        [_cell(ws, "Variance above the tolerable deviation", fill=_F_DEV),
         _cell(ws, f"{tol:g}%", _F_BOLD)]
    )  # fmt: skip
    if r.missing:
        s.note("Not loaded, so left blank: " + "; ".join(r.missing) + ".")
    if not r.months:
        s.note("No portfolio file loaded: the reconciliation needs it.")
        return
    s.append([])
    letters = {k: get_column_letter(j + 2) for j, k in enumerate(range(len(layout)))}
    qcol = {i: letters[j] for j, (k, v) in enumerate(layout) if k == "q" for i in [v[1]]}
    mcols = {i: [letters[j] for j, (k, v) in enumerate(layout) if k == "m" and v in ms]
             for i, (_, ms) in enumerate(qs)}  # fmt: skip
    head = [_cell(ws, "Revenue Type", _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER)]
    for k, v in layout:
        h = (v.strftime("%b-%y") if k == "m" else v[0] if k == "q"
             else "Variance Value" if k == "vv" else "Variance %")  # fmt: skip
        head.append(_cell(ws, h, _F_HEAD, _FILL_HEAD, align=_WRAP, border=_BORDER))
    s.append(head)

    def lakh(row_label: str, v: float | None) -> float | None:
        if v is None:
            return None
        return v if row_label in reco.COUNTS or row_label.endswith("Count") else v / 1e5

    def write_row(label: str, vals: dict, month_formula=None, bold=False) -> int:
        """vals: month -> number (already in lakh); month_formula(col, row) -> formula."""
        row = s.row + 1
        font = _F_BOLD if bold else _F
        cells = [_cell(ws, label, font, border=_BORDER)]
        qv: dict[int, float] = {}
        for k, v in layout:
            if k == "m":
                f = month_formula(letters[layout.index((k, v))], row) if month_formula else None
                cells.append(
                    _cell(ws, f if f else vals.get(v), font, fmt=_FMT["num"], border=_BORDER,
                          formula=bool(f))
                )  # fmt: skip
            elif k == "q":
                i = v[1]
                qv[i] = sum(vals.get(m) or 0 for m in qs[i][1])
                ms = mcols[i]
                cells.append(_cell(ws, f"=SUM({ms[0]}{row}:{ms[-1]}{row})", _F_BOLD,
                                   fmt=_FMT["num"], border=_BORDER, formula=True))  # fmt: skip
            else:
                i = v
                a, b = qcol[i], qcol[i - 1]
                prev, cur = qv.get(i - 1) or 0, qv.get(i) or 0
                pct = (cur - prev) / prev * 100 if prev else 0
                fill = _F_DEV if abs(pct) > tol + 1e-9 else None
                if k == "vv":
                    cells.append(_cell(ws, f"={a}{row}-{b}{row}", fill=fill, fmt=_FMT["num"],
                                       border=_BORDER, formula=True))  # fmt: skip
                else:
                    f = f"=IFERROR(({a}{row}-{b}{row})/{b}{row},0)"
                    cells.append(_cell(ws, f, fill=fill, fmt="0.00%", border=_BORDER, formula=True))
        s.append(cells)
        return row

    def group(text: str) -> None:
        s.append([_cell(ws, text, _F_BOLD, _FILL_GROUP, border=_BORDER)]
                 + [_cell(ws, None, fill=_FILL_GROUP, border=_BORDER) for _ in layout])  # fmt: skip

    def vals_of(block: str, label: str) -> dict:
        return {m: lakh(label, r.get(block, label, m)) for m in r.months}

    s.section("Product Wise", len(layout) + 1)
    rows_at: dict[tuple[str, str], int] = {}
    numbers: dict[tuple[str, str], dict] = {}
    for p in r.products:
        group(p)
        for label in reco.PRODUCT_METRICS:
            if label == "Average":
                o, c = numbers[(p, "Opening POS")], numbers[(p, "Closing POS")]
                vals = {m: ((o.get(m) or 0) + (c.get(m) or 0)) / 2 for m in r.months}
                ro, rc = rows_at[(p, "Opening POS")], rows_at[(p, "Closing POS")]
                rows_at[(p, label)] = write_row(
                    label, vals, lambda col, _row, ro=ro, rc=rc: f"=({col}{ro}+{col}{rc})/2"
                )
            else:
                vals = vals_of(p, label)
                rows_at[(p, label)] = write_row(label, vals)
            numbers[(p, label)] = vals
    group("Total")
    for label in reco.PRODUCT_METRICS:
        vals = {m: sum(numbers[(p, label)].get(m) or 0 for p in r.products) for m in r.months}
        refs = [rows_at[(p, label)] for p in r.products]
        total = lambda col, _row, refs=refs: "=" + "+".join(f"{col}{x}" for x in refs)  # noqa: E731
        write_row(label, vals, total, bold=True)
    labels = [b[0] for b in reco.BUCKETS] + [reco.AGENTS_ROW]
    for part in ("Principal", "Interest"):
        s.append([])
        group(part)
        for label in labels:
            vals = vals_of(part, label)
            rows_at[(part, label)] = write_row(label, vals)
            numbers[(part, label)] = vals
    s.append([])
    group("Total collections (principal + interest)")
    for label in labels:
        a, b = rows_at[("Principal", label)], rows_at[("Interest", label)]
        vals = {m: (numbers[("Principal", label)].get(m) or 0)
                + (numbers[("Interest", label)].get(m) or 0) for m in r.months}  # fmt: skip
        write_row(label, vals, lambda col, _row, a=a, b=b: f"={col}{a}+{col}{b}", bold=True)
    if r.insurance:
        s.append([])
        group("Insurance")
        for t in r.insurance:
            label = t.replace("_", " ").title() + " - Count"
            write_row(label, {m: r.get("Insurance", t, m) for m in r.months})
    s.append([])
    s.note(
        "POS is on the fee grid's basis: Standard POS (0 to 90 DPD, not written off). "
        "Opening POS = the previous month's Closing POS; Substandard POS = over 90 DPD, "
        "not written off. Average = (Opening + Closing) / 2. Fee Collected = "
        "LPF and other charges net of waivers and refunds. Collections by the DPD at the "
        "start of the month; agents = collected_by other than the BC. Quarter = sum of its "
        "months, as in the Master Reco; variance against the previous quarter."
    )


# --- 7c. High-risk samples and customers -------------------------------------------------


def _risk_list(wb, title, ctx: Ctx, con, kind: str, count: int) -> None:
    """The high-risk LANs or customers to test, with why each was picked and how the risk
    rating is given."""
    lan = kind == "lan"
    who = "LAN" if lan else "customer"
    cols = [
        Col("S.No", "sno", "int"),
        Col("Basis of selection", "basis", "text"),
        *(
            _PROFILE
            if lan
            else [
                Col("Unique ID (customer_id)", "customer_id"),
                Col("Branch", "branch_code"),
                Col("Products", "products"),
                Col("Loans", "loans", "int"),
                Col("Distinct LANs flagged", "lans_flagged", "int"),
                Col("POS (latest month)", "closing_pos", "amount"),
                Col("Worst DPD", "dpd", "int"),
            ]
        ),
        Col("Exceptions", "exceptions", "int"),
        Col("High", "high", "int"),
        Col("Medium", "medium", "int"),
        Col("Low", "low", "int"),
        Col("Tests that flagged it", "analytics", "int"),
        Col("Analytics Codes", "refs", "text"),
        Col("Amount at risk", "amount_at_risk", "amount"),
        Col("Points: severity", "pts_severity", "num"),
        Col("Points: tests", "pts_analytics", "num"),
        Col("Points: amount", "pts_amount", "num"),
        Col("Points: NPA", "pts_npa", "num"),
        Col("Points: DPD", "pts_dpd", "num"),
        Col("Risk score", "risk_score", "num"),
        Col("Risk rating", "risk_rating"),
        Col("Tested by / date", "tested_by", "text"),
        Col("Result of testing", "result", "text"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-07" if lan else "AW-07C",
        f"The high-risk {who}s to test ({count} set in Analytics settings), covering every "
        "type of exception; the basis is below the list.",
        cols,
        ctx,
        freeze_col="C",
    )
    table, key = ("_lan_risk", "lan") if lan else ("_cust_risk", "customer_id")
    rows = insights.pick_samples(con, table, key, count)
    total = con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]
    for i, r in enumerate(rows, 1):
        s.record(dict(r, sno=i), {"tested_by": _FILL_INPUT, "result": _FILL_INPUT})
    if not rows:
        s.note(f"No {who}s with exceptions in this run, or the count in Analytics settings is 0.")
    s.filter()
    sc = insights.SCORING
    sp = sc["severity_points"]
    covered = sum(1 for r in rows if str(r.get("basis", "")).startswith("Covers"))
    s.append([])
    s.section("Basis of selection", 4)
    for t in (
        f"Population: {total:,} {who}s with at least one exception in this run. Sample: "
        f"{len(rows):,} ({count:,} asked for in Analytics settings).",
        f"Coverage: {covered:,} picked first so every test with exceptions is represented by "
        "its highest-scored "
        f"{who} (the data completeness tests, {', '.join(insights.COMPLETENESS_PREFIXES)}, "
        "are left out: they test the files, not a loan). If there are more such tests than the "
        "count, the sample grows to cover them all.",
        "The rest: the highest risk scores, preferring branches not yet in the sample, so the "
        "sample spreads across the book rather than one branch.",
        f"Risk score = severity points (High {sp['High']}, Medium {sp['Medium']}, Low "
        f"{sp['Low']} per exception) + {sc['analytic_points']} per distinct test that flagged "
        f"it + {sc['amount_points_per_lakh']} per lakh of amount at risk (at most "
        f"{sc['amount_points_cap']}) + {sc['npa_points']} if NPA (over 90 DPD) + "
        f"{sc['dpd_points_per_30']} per 30 days past due"
        + ("" if lan else " on the customer's worst loan")
        + ". Each part is a column above, so the score can be traced.",
        "Risk rating: High = a High-severity exception or NPA; Medium = any other exception "
        "or over 30 DPD; Low = the rest.",
        "Record the testing in the yellow columns.",
    ):
        s.append([_cell(s.ws, t)])


# --- 10. Configuration ---------------------------------------------------------------------


def _config(wb, title, ctx: Ctx, e: Engagement, st: dict, run: RunData) -> None:
    """The settings the run used, as on the Analytics settings screen, and every test
    parameter with its default and the value used."""
    from bcfee import settings as cfg

    cols = [
        Col("Program", "program"),
        Col("Type of Analytics", "section", "text"),
        Col("Analytics Code", "ref"),
        Col("Subheader", "title", "text"),
        Col("Parameter", "label", "text"),
        Col("Unit", "unit_label"),
        Col("Default", "default"),
        Col("Value set for this client", "value"),
        Col("Value used in this run", "used"),
    ]
    s = Sheet(
        wb,
        title,
        "AW-13",
        "The configuration behind this workbook: engagement values, review period, bank "
        "holidays, team and every test parameter.",
        [],
        ctx,
        widths=[36] + [c.width for c in cols[1:]],
    )
    ws = s.ws

    def pair(label: str, v: Any) -> None:
        if isinstance(v, list):
            v = ", ".join(str(x) for x in v) or "None"
        s.append(
            [
                _cell(ws, label, _F_BOLD, _FILL_LABEL, border=_BORDER),
                _cell(
                    ws,
                    v if v not in (None, "") else "-",
                    fmt=_FMT["date"] if isinstance(v, date) else None,
                    align=_WRAP,
                    border=_BORDER,
                ),
            ]
        )

    s.section("Engagement", 4)
    for label, key in (
        ("Client", "client"),
        ("Period", "period"),
        ("Financial year start", "fy_start"),
        ("Financial year end", "fy_end"),
        ("Threshold (₹)", "threshold"),
        ("Prepared by", "prepared_by"),
        ("Reviewed by", "reviewed_by"),
    ):
        pair(label, st.get(key))
    s.append([])
    s.section("Review period (the fee schedule and the summary use it)", 4)
    pair("Start (blank = financial year start)", st["review"].get("period_start"))
    pair("End (blank = financial year end)", st["review"].get("period_end"))
    s.append([])
    s.section("Bank holidays (Sundays always count as odd days)", 4)
    pair("Holidays", [str(d) for d in st.get("holidays") or []])
    s.append([])
    if st.get("categories"):
        s.section("Client categories mapped to standard categories", 4)
        for key, values in st["categories"].items():
            by: dict[str, list[str]] = {}
            for value, std in values.items():
                by.setdefault(std, []).append(value or "(blank)")
            for std, names in by.items():
                pair(f"{key} = {std}", names)
        s.append([])
    s.section("Engagement team", 4)
    for label, key in (
        ("Firm", "firm"),
        ("FRN", "frn"),
        ("Partner", "partner"),
        ("Preparer", "preparer"),
        ("Reviewer", "reviewer"),
    ):
        pair(label, (st.get("team") or {}).get(key))
    s.append([])
    s.section("Run", 4)
    m = run.manifest
    pair("Run ID", run.run_id)
    pair("Programs run", [program_name(x) for x in m.get("sheets") or []])
    pair("Period of the run", ctx.period)
    pair("Data as on", m.get("as_on_date"))
    s.append([])
    if m.get("loads"):
        names = {r.slug: r.name for r in load_dictionary().reports}

        def said(x: dict) -> str:
            text = f"{x['source_name']}, as on {date.fromisoformat(x['as_on_date']):%d-%m-%Y}"
            return text + (f", {x['rows_silver']:,} rows" if "rows_silver" in x else "")

        s.section("Files used in this run", 4)
        for x in m["loads"]:
            pair(names.get(x["report"], x["report"]), said(x))
        for x in m.get("left_out") or []:
            pair(f"Left out: {names.get(x['report'], x['report'])}", said(x))
        s.append([])
    params = cfg.parameter_catalog(run.specs)
    s.section(f"Test parameters ({len(params)})", len(cols))
    s.cols = cols
    s.header(cols)
    used = {
        ref: json.loads(r.get("parameters") or "{}")
        for ref, r in ((x["ref"], x) for x in check_table(run))
        if r.get("parameters") not in (None, "")
    }
    for p in params:
        value = (st.get("params") or {}).get(p["key"])
        u = used.get(p["ref"], {}).get(p["name"])
        s.record(
            {
                **p,
                "program": program_name(p["sheet"]),
                "value": value,
                "used": u if u is not None else (value if value is not None else p["default"]),
            },
            {"value": _FILL_INPUT} if value is not None else None,
        )
    s.filter()
