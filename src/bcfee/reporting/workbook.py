"""Excel working papers for the audit file.

One workbook per export, written once to
``exports/run_id=<run>/working_papers_<stamp>-<id>.xlsx``:

* **Run** - engagement, period, code version, and every client file the run read
  (name, tape, SHA-256, rows), so each number traces back to its source.
* **Summary** - coverage by Type of Analytics and by fee stream (F1 to F9), with the
  recomputed fee, the booked fee and the difference for the period.
* **Fee Recompute** - recomputed vs booked fee by month and stream.
* **A4A** / **A4B** - the programs in their own 15 columns (Analytics Code ... Team
  Conclusion), Status, Total population, Exception Count and Sample Size filled from the
  run and the review log, and a draft Team Conclusion; then exceptions by severity, open
  items, amount at risk and the parameters used.
* **Exception Log** - every exception with its disposition, reviewer and comment.
* **One tab per check with exceptions** - the exceptions with their check-specific detail
  fields as columns, largest amount at risk first.

Tabs are capped at ``max_rows`` rows (the parquet files hold everything); a capped tab says
so in its first row.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill

from bcfee.reporting import summary
from bcfee.reporting.results import RunData, _eng, check_table, load_run
from bcfee.storage import Engagement
from bcfee.storage.parquet import LayerWriteError

EXCEL_MAX_ROWS = 1_048_576
_HEAD_FILL = PatternFill("solid", fgColor="1F3A5F")
_HEAD_FONT = Font(bold=True, color="FFFFFF")
_GROUP_FILL = PatternFill("solid", fgColor="DCE6F1")
_BOLD = Font(bold=True)
_NOTE = Font(italic=True, color="7F7F7F")
_WRAP = Alignment(wrap_text=True, vertical="top")
_TOP = Alignment(vertical="top")
_STATUS_FILL = {
    "Run, exceptions to review": PatternFill("solid", fgColor="FCE4D6"),
    "Run failed": PatternFill("solid", fgColor="F8CBAD"),
    "Reviewed": PatternFill("solid", fgColor="E2EFDA"),
    "Run, no exceptions": PatternFill("solid", fgColor="E2EFDA"),
    "Not run, data not received": PatternFill("solid", fgColor="EDEDED"),
}
_MONEY = "#,##0.00"

_CHECK_COLS = [
    ("Analytics Code", "ref", 10),
    ("Types of Analytics", "group", 20),
    ("Intended for which BC Fee test", "fee_tests", 22),
    ("Risk", "risk", 34),
    ("Subheader", "title", 26),
    ("Analytical Procedure", "procedure", 60),
    ("Reports used", "reports", 24),
    ("Columns Used", "columns", 34),
    ("Assertion", "assertions", 14),
    ("Core/Non Core", "priority", 10),
    ("Status", "status", 22),
    ("Total population", "population", 12),
    ("Exception Count", "exceptions", 11),
    ("Sample Size", "sample_size", 9),
    ("Team Conclusion", "conclusion", 36),
    ("High", "high", 7),
    ("Medium", "medium", 8),
    ("Low", "low", 7),
    ("Open", "open", 7),
    ("Amount at Risk", "amount_at_risk", 16),
    ("Parameters Used", "parameters", 36),
    ("Run Note", "message", 36),
]
_WRAP_COLS = {
    "risk",
    "procedure",
    "reports",
    "columns",
    "conclusion",
    "parameters",
    "message",
    "fee_tests",
    "group",
    "title",
}

_EXC_COLS = [
    ("Check", "check_ref", 9),
    ("Entity Type", "entity_type", 12),
    ("Entity", "entity_id", 22),
    ("Severity", "severity", 9),
    ("Amount at Risk", "amount_at_risk", 16),
    ("Expected", "expected", 16),
    ("Actual", "actual", 16),
    ("Difference", "difference", 14),
    ("As On", "as_on_date", 11),
    ("Source Report", "source_report", 18),
    ("Source Row", "source_row_no", 10),
]
_DISP_COLS = [
    ("Disposition", "status", 22),
    ("Reviewer", "reviewer", 14),
    ("Comment", "comment", 40),
]


def _value(v: Any) -> Any:
    if isinstance(v, dict | list):
        v = json.dumps(v, default=str)
    if isinstance(v, str):
        v = ILLEGAL_CHARACTERS_RE.sub("", v)  # characters Excel cannot hold
    return v


def _cell(ws, v, font=None, fill=None, fmt=None, align=None) -> WriteOnlyCell:
    """A cell holding ``v``. Text from client files and reviewers is never a formula."""
    v = _value(v)
    c = WriteOnlyCell(ws, value=v)
    if isinstance(v, str) and v.startswith("="):
        c.data_type = "s"
    if font:
        c.font = font
    if fill:
        c.fill = fill
    if fmt:
        c.number_format = fmt
    if align:
        c.alignment = align
    return c


def _header(ws, cols) -> None:
    for i, (_, _, w) in enumerate(cols):
        ws.column_dimensions[_col_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.append([_cell(ws, h, _HEAD_FONT, _HEAD_FILL, align=_WRAP) for h, _, _ in cols])


def _col_letter(i: int) -> str:
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


_MONEY_KEYS = {"amount_at_risk", "difference"}
_NUMERIC_TEXT = {"expected", "actual"}


def _as_number(v: Any) -> Any:
    """Expected / actual are stored as text; show numbers as numbers."""
    if isinstance(v, str):
        try:
            return Decimal(v)
        except ArithmeticError:
            return v
    return v


def _row(ws, cols, rec: dict) -> list:
    out = []
    for _, k, _ in cols:
        v = rec.get(k)
        if k in _NUMERIC_TEXT:
            v = _as_number(v)
        fmt = None
        if isinstance(v, Decimal) or (k in _MONEY_KEYS and v is not None):
            fmt = _MONEY
        elif isinstance(v, date):
            fmt = "yyyy-mm-dd"
        fill = _STATUS_FILL.get(v) if k == "status" else None
        out.append(_cell(ws, v, fmt=fmt, fill=fill, align=_TOP))
    return out


def _run_sheet(wb: Workbook, run: RunData, e: Engagement) -> None:
    ws = wb.create_sheet("Run")
    ws.column_dimensions["A"].width = 26
    for c in "BCDEFG":
        ws.column_dimensions[c].width = 22
    ws.column_dimensions["E"].width = 68
    m = run.manifest
    info = [
        ("Engagement", m.get("engagement") or e.root.name),
        ("Run ID", run.run_id),
        ("Run at (UTC)", m.get("created_at")),
        ("Period", f"{m.get('period_start')} to {m.get('period_end')}"),
        ("Data as on", m.get("as_on_date")),
        ("Programs", ", ".join(s.upper() for s in m.get("sheets") or [])),
        ("Code version", m.get("code_version")),
        ("Exported at (UTC)", datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")),
    ]
    ws.append([_cell(ws, "Working papers: run manifest", Font(bold=True, size=13))])
    for k, v in info:
        ws.append([_cell(ws, k, _BOLD), _cell(ws, v)])
    ws.append([])
    ws.append([_cell(ws, "Client files read by this run", _BOLD)])
    head = ["Report", "As on", "Rows (Silver)", "Rows rejected", "File", "SHA-256", "Load ID"]
    ws.append([_cell(ws, h, _HEAD_FONT, _HEAD_FILL) for h in head])
    for ld in sorted(m.get("loads") or [], key=lambda x: (x["report"], x["as_on_date"])):
        ws.append(
            [
                ld["report"],
                ld["as_on_date"],
                ld["rows_silver"],
                ld["rows_rejected"],
                ld["source_name"],
                ld["sha256"],
                ld["load_id"],
            ]
        )


_SUMMARY_FILL = {
    "Done": PatternFill("solid", fgColor="E2EFDA"),
    "Open": PatternFill("solid", fgColor="FCE4D6"),
}


def _table(ws, head: list[str], rows: list[list], money: set[int] = frozenset(), status_col=None):
    ws.append([_cell(ws, h, _HEAD_FONT, _HEAD_FILL, align=_WRAP) for h in head])
    for r in rows:
        cells = []
        for i, v in enumerate(r):
            fill = _SUMMARY_FILL.get(v) if i == status_col else None
            cells.append(_cell(ws, v, fmt=_MONEY if i in money else None, fill=fill, align=_TOP))
        ws.append(cells)


def _summary_sheet(wb: Workbook, run: RunData, con) -> None:
    ws = wb.create_sheet("Summary")
    for i, w in enumerate((8, 36, 9, 8, 9, 11, 12, 9, 16, 9, 34)):
        ws.column_dimensions[_col_letter(i)].width = w
    ws.append([_cell(ws, "BC Fee analytics: run summary", Font(bold=True, size=13))])
    ws.append(
        [
            _cell(
                ws,
                f"Run {run.run_id}. Done = every test ran and every exception has a "
                "review decision.",
                _NOTE,
            )
        ]
    )
    ws.append([])
    ws.append([_cell(ws, "By Type of Analytics", _BOLD)])
    _table(
        ws,
        [
            "Program",
            "Type of Analytics",
            "Tests",
            "Run",
            "No data",
            "With exceptions",
            "Exceptions",
            "Open",
            "Amount at risk",
            "Status",
            "Not run",
        ],
        [
            [
                t["sheet"],
                t["type"],
                t["tests"],
                t["run"],
                t["no_data"],
                t["with_exceptions"],
                t["exceptions"],
                t["open"],
                t["amount_at_risk"],
                t["status"],
                t["not_run"],
            ]
            for t in summary.by_type(run)
        ],
        money={8},
        status_col=9,
    )
    ws.append([])
    ws.append([_cell(ws, "By fee stream (recomputed vs booked for months with a booking)", _BOLD)])
    _table(
        ws,
        [
            "Fee",
            "Stream",
            "Tests",
            "With exceptions",
            "Exceptions",
            "Open",
            "Recomputed",
            "Booked",
            "Difference",
            "Status",
            "Tests",
        ],
        [
            [
                f["fee_code"],
                f["stream"],
                f["tests"],
                f["with_exceptions"],
                f["exceptions"],
                f["open"],
                f["recomputed"],
                f["booked"],
                f["difference"],
                f["status"],
                f["tests_list"],
            ]
            for f in summary.by_fee(run, con)
        ],
        money={6, 7, 8},
        status_col=9,
    )


def _fee_sheet(wb: Workbook, con) -> None:
    from bcfee.reporting.portfolio import fee_comparison

    df = fee_comparison(con) if con is not None else None
    if df is None or df.empty:
        return
    ws = wb.create_sheet("Fee Recompute")
    for i, w in enumerate((12, 8, 32, 16, 16, 16)):
        ws.column_dimensions[_col_letter(i)].width = w
    ws.freeze_panes = "A2"
    _table(
        ws,
        ["Month", "Fee", "Stream", "Recomputed", "Booked", "Difference (booked - recomputed)"],
        [
            [r.month, r.fee_code, r.stream, r.recomputed, r.booked, r.difference]
            for r in df.itertuples()
        ],
        money={3, 4, 5},
    )


def _checks_sheet(wb: Workbook, name: str, rows: list[dict]) -> None:
    ws = wb.create_sheet(name)
    _header(ws, _CHECK_COLS)
    wrap = [i for i, (_, k, _) in enumerate(_CHECK_COLS) if k in _WRAP_COLS]
    for r in rows:
        rec = dict(r)
        if rec.get("parameters") in ("{}", None):
            rec["parameters"] = None
        cells = _row(ws, _CHECK_COLS, rec)
        for i in wrap:
            cells[i].alignment = _WRAP
        ws.append(cells)


def _sorted_exceptions(rows: list[dict]) -> list[dict]:
    sev = {"High": 0, "Medium": 1, "Low": 2}
    return sorted(
        rows,
        key=lambda r: (
            r["check_ref"],
            sev.get(r["severity"], 3),
            -(float(r["amount_at_risk"]) if r["amount_at_risk"] is not None else 0.0),
            str(r["entity_id"]),
        ),
    )


def _capped_note(ws, n: int, cap: int) -> None:
    if n > cap:
        ws.append(
            [
                _cell(
                    ws,
                    f"First {cap:,} of {n:,} rows; the full list is in the run's parquet.",
                    _NOTE,
                )
            ]
        )


def _log_sheet(wb: Workbook, exc: list[dict], cap: int) -> None:
    ws = wb.create_sheet("Exception Log")
    cols = _EXC_COLS + _DISP_COLS
    _header(ws, cols)
    _capped_note(ws, len(exc), cap)
    for r in exc[:cap]:
        ws.append(_row(ws, cols, r))


def _safe_title(ref: str, used: set[str]) -> str:
    t = ref[:31]
    n = 2
    while t in used:
        t = f"{ref[:27]} ({n})"
        n += 1
    used.add(t)
    return t


def _check_tab(wb: Workbook, ref: str, title: str, rows: list[dict], cap: int, used: set[str]):
    ws = wb.create_sheet(_safe_title(ref, used))
    keys: list[str] = []
    parsed = []
    for r in rows[:cap]:
        try:
            d = json.loads(r["details"]) if r.get("details") else {}
        except ValueError:
            d = {}
        parsed.append(d)
        for k in d:
            if k not in keys:
                keys.append(k)
    cols = _EXC_COLS[1:] + [(k, f"d:{k}", 16) for k in keys] + _DISP_COLS
    ws.append([_cell(ws, f"{ref} {title}", Font(bold=True, size=12))])
    _capped_note(ws, len(rows), cap)
    for i, (_, _, w) in enumerate(cols):
        ws.column_dimensions[_col_letter(i)].width = w
    ws.append([_cell(ws, h, _HEAD_FONT, _HEAD_FILL, align=_WRAP) for h, _, _ in cols])
    for r, d in zip(rows[:cap], parsed, strict=True):
        rec = dict(r)
        rec.update({f"d:{k}": v for k, v in d.items()})
        ws.append(_row(ws, cols, rec))


def _catalog(e: Engagement):
    """A catalog connection for the fee figures, or None when the engagement has no data."""
    try:
        from bcfee.reporting.portfolio import connect

        return connect(e)
    except Exception:  # noqa: BLE001 - the papers are still written without fee figures
        return None


def write_working_papers(
    engagement: Engagement | str | Path,
    run_id: str | None = None,
    out: Path | None = None,
    max_rows: int = 50_000,
) -> Path:
    """Write the working-paper workbook for a run (default: the newest) and return its path.

    The file is new each time; an existing path is never overwritten.
    """
    e = _eng(engagement)
    run = load_run(e, run_id)
    if out is None:
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
        out = e.root / "exports" / f"run_id={run.run_id}" / f"working_papers_{stamp}.xlsx"
    out = Path(out)
    if out.exists():
        raise LayerWriteError(f"{out} already exists; exports are written once")
    out.parent.mkdir(parents=True, exist_ok=True)
    cap = min(max_rows, EXCEL_MAX_ROWS - 3)

    rows = check_table(run)
    exc = _sorted_exceptions(run.exceptions.to_pylist())
    con = _catalog(e)
    wb = Workbook(write_only=True)
    try:
        _run_sheet(wb, run, e)
        _summary_sheet(wb, run, con)
        _fee_sheet(wb, con)
    finally:
        if con is not None:
            con.close()
    for sheet in ("A4A", "A4B"):
        part = [r for r in rows if r["sheet"].upper() == sheet]
        if part:
            _checks_sheet(wb, sheet, part)
    _log_sheet(wb, exc, cap)
    used = {"Run", "Summary", "Fee Recompute", "A4A", "A4B", "Exception Log"}
    by_ref: dict[str, list[dict]] = {}
    for r in exc:
        by_ref.setdefault(r["check_ref"], []).append(r)
    for r in rows:
        if by_ref.get(r["ref"]):
            _check_tab(wb, r["ref"], r["title"], by_ref[r["ref"]], cap, used)
    wb.save(out)
    return out
