"""Generate the check catalog (``checks/a4a``, ``checks/a4b``) from the program workbooks.

Each test row of sheet A4A (analytics program) or A4B (fraud program) becomes
``checks/<sheet>/<code>.yaml`` with the workbook's columns: type of analytics, the BC fee
tests it is aimed at (F1 to F9), risk, subheader, procedure, reports and columns used,
assertions and Core / Non Core. The implementation (``impl``) and any reviewed fields not
taken from the workbook are kept when the file already exists, so the workbook can be
re-read at any time::

    bcfee catalog build --workbook <A4A.xlsx> --fraud <A4B.xlsx>
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import openpyxl
import yaml

from bcfee.dictionary import load_dictionary

CODE_HEADER = "Analytics Code"
#: "[GL] Booked fee by stream and month" in the programs, as fee ledger columns.
GL_COLUMNS = ("fee_month", "fee_code", "entry_type", "fee_amount")
_REF = re.compile(r"^[A-Z]{3}-\d{2}$")
_LINE = re.compile(r"^\s*\[(\w+)\]\s*(.*)$")

#: Fields read from the workbook (overwritten on every build); everything else is kept.
WORKBOOK_FIELDS = (
    "ref",
    "source_sheet",
    "source_row",
    "group",
    "group_code",
    "fee_tests",
    "risk",
    "title",
    "procedure",
    "flag_if",
    "reports",
    "columns",
    "data_source_raw",
    "assertions",
    "priority",
)


def _s(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _lines(v: Any) -> list[str]:
    return [x.strip() for x in _s(v).splitlines() if x.strip()]


def _report_name(num: str) -> str:
    d = load_dictionary()
    for r in d.reports:
        if r.number == num:
            return r.name
    return num


def read_program(path: str | Path) -> list[dict[str, Any]]:
    """The test rows of a program workbook as spec dicts (workbook fields only)."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = next(s for s in ("A4A", "A4B") if s in wb.sheetnames)
        rows = list(wb[sheet].iter_rows(values_only=True))
    finally:
        wb.close()
    hi = next(i for i, r in enumerate(rows) if any(_s(c) == CODE_HEADER for c in r))
    head = [_s(c) for c in rows[hi]]
    ix = {h: i for i, h in enumerate(head) if h}
    out = []
    for n, row in enumerate(rows[hi + 1 :], start=hi + 2):
        cells = list(row) + [None] * 20
        code = _s(cells[ix[CODE_HEADER]])
        if not _REF.match(code):
            continue
        proc = _s(cells[ix["Analytical Procedure"]])
        flag = ""
        if "Flag if:" in proc:
            flag = proc.split("Flag if:", 1)[1].strip()
        reports, cols = [], {}
        for line in _lines(cells[ix["Reports used"]]):
            m = _LINE.match(line)
            if m:
                reports.append({"number": m.group(1), "name": _report_name(m.group(1))})
        for line in _lines(cells[ix["Columns Used"]]):
            m = _LINE.match(line)
            if m and m.group(1) == "GL":
                cols[_report_name("GL")] = list(GL_COLUMNS)
            elif m:
                cols[_report_name(m.group(1))] = [
                    c.strip().lower() for c in m.group(2).split(",") if c.strip()
                ]
        out.append(
            {
                "ref": code,
                "source_sheet": sheet,
                "source_row": n,
                "group": _s(cells[ix["Types of Analytics"]]),
                "group_code": code.split("-")[0],
                "fee_tests": _lines(cells[ix["Intended for which BC Fee test"]]),
                "risk": _s(cells[ix["Risk"]]),
                "title": _s(cells[ix["Subheader"]]),
                "procedure": proc,
                "flag_if": flag,
                "reports": reports,
                "columns": cols,
                "data_source_raw": ", ".join(r["name"] for r in reports),
                "assertions": [a.strip() for a in re.split(r"[,;]", _s(cells[ix["Assertion"]]))],
                "priority": _s(cells[ix["Core/Non Core"]]),
            }
        )
    return out


def build(paths: list[str | Path], root: Path) -> list[Path]:
    """Write (or refresh) the spec YAML of every test in ``paths``. Returns the files."""
    written = []
    for p in paths:
        for spec in read_program(p):
            folder = root / spec["source_sheet"].lower()
            folder.mkdir(parents=True, exist_ok=True)
            f = folder / f"{spec['ref'].lower().replace('-', '_')}.yaml"
            old = yaml.safe_load(f.read_text(encoding="utf-8")) if f.exists() else {}
            doc = {k: spec[k] for k in WORKBOOK_FIELDS}
            for k, v in (old or {}).items():
                if k not in WORKBOOK_FIELDS:
                    doc[k] = v
            doc.setdefault(
                "impl",
                {
                    "kind": "sql",
                    "file": f"checks/{folder.name}/{f.stem}.sql",
                    "status": "implemented",
                },
            )
            f.write_text(
                "# Generated from the program workbook by `bcfee catalog build`; workbook\n"
                "# fields are refreshed on every build, other fields are kept.\n"
                + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=92),
                encoding="utf-8",
            )
            written.append(f)
    return written
