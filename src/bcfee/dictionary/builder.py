"""Build the dictionary from the BC fee workbooks.

Sources, in order:

1. **Standard column names**: the ``Reports & Columns`` sheet of the A4A analytics program
   (or the ``Standard Columns`` sheet of the standard column names workbook). One row per
   report column: report number, standard name, meaning, format / allowed values,
   Core / Additional and Key.
2. **Procedure refs**: the ``Columns Used`` cells of sheet A4A (analytics program) and, when
   given, sheet A4B (fraud program). ``[4] RECEIPT_ID, LAN`` puts the test's code on those
   columns of report 4.
3. ``data/aliases.yaml``: client header variants for each standard column, and client file
   names for each report (hand-kept).
4. ``data/extensions.yaml``: the reports outside the 11-report list that the app needs (the
   fee ledger [GL] and the Bank's control totals [CT]).

Run ``bcfee dictionary build --workbook <A4A.xlsx> [--fraud <A4B.xlsx>]`` after a workbook
changes; it rewrites ``bcfee/dictionary/data/dictionary.yaml``, which is committed so the app
and CI never need the workbooks.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import openpyxl
import yaml

from bcfee.dictionary.models import (
    PII_COLUMNS,
    ColumnSpec,
    Dictionary,
    ReportSpec,
    Required,
    Scope,
    normalise_header,
    squash,
)
from bcfee.types import DataType

COLUMN_SHEETS = ("Reports & Columns", "Standard Columns")
COLUMN_HEADER = "Standard Column Name"
REPORT_HEADER = "Short name used in A4A"
PROGRAM_SHEETS = ("A4A", "A4B")
CODE_HEADER = "Analytics Code"

#: Table names for the report numbers. Short, stable and used everywhere (views, folders).
SLUGS: dict[str, str] = {
    "1": "portfolio",
    "2": "customer_master",
    "3": "disbursements",
    "4": "collections",
    "5": "loan_events",
    "6": "charges",
    "7": "accounts_opened",
    "8": "cash_transactions",
    "9": "insurance",
    "10": "scheme_enrolments",
    "11": "complaints",
}

#: Names used when the workbook has no short-name table (the standard column names file).
DEFAULT_NAMES: dict[str, str] = {
    "1": "Portfolio file",
    "2": "Customer Master",
    "3": "Disbursement register",
    "4": "Collections file",
    "5": "Write-off / restructure / transfer lists",
    "6": "LPF and other charges",
    "7": "Accounts opened",
    "8": "Cash transactions",
    "9": "Insurance policies",
    "10": "Scheme enrolments",
    "11": "Complaints registers",
}

DATA_DIR = Path(__file__).parent / "data"
ALIASES_PATH = DATA_DIR / "aliases.yaml"
EXTENSIONS_PATH = DATA_DIR / "extensions.yaml"

_ALLOWED_TOKEN = re.compile(r"^(?:[A-Z][A-Z0-9_]*|>?\d+(?:-\d+)?)$")
_REF = re.compile(r"^[A-Z]{3}-\d{2}$")
_USED = re.compile(r"^\s*\[(\w+)\]\s*(.*)$")


class DictionaryError(ValueError):
    """The workbook breaks a rule the dictionary relies on."""


def _str(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _num(v: Any) -> str:
    s = _str(v)
    return s[:-2] if s.endswith(".0") else s


def parse_format(fmt: str) -> tuple[DataType, tuple[str, ...]]:
    """Business type and allowed values from a ``Format / allowed values`` cell.

    ``Date (DD-MM-YYYY)`` -> Date; ``Number, 2 decimals (₹)`` -> Amount;
    ``Rate (percent)`` -> Rate; ``Whole number`` -> Integer; ``Y / N`` -> Flag;
    ``Text: MFI / BMS`` -> Code with allowed values (only when every value is a code, so
    ``PROCESSING_FEE / name of other charge`` allows any value); ``Time (...)`` and
    ``Text`` -> Text.
    """
    f = fmt.strip()
    low = f.lower()
    if low.startswith("date"):
        return DataType.DATE, ()
    if low.startswith("number"):
        return DataType.AMOUNT, ()
    if low.startswith("rate"):
        return DataType.RATE, ()
    if low.startswith("whole number"):
        return DataType.INTEGER, ()
    if low.replace(" ", "") in ("y/n", "yes/no"):
        return DataType.FLAG, ()
    if low.startswith("text:"):
        vals = tuple(v.strip() for v in f.split(":", 1)[1].split("/") if v.strip())
        if vals and all(_ALLOWED_TOKEN.match(v) for v in vals):
            return DataType.CODE, vals
        return DataType.CODE, ()
    return DataType.TEXT, ()


def _rows(wb, names: tuple[str, ...]) -> list[tuple]:
    for n in names:
        if n in wb.sheetnames:
            return list(wb[n].iter_rows(values_only=True))
    raise DictionaryError(f"none of the sheets {names} found")


def _find(rows: list[tuple], label: str) -> tuple[int, int] | None:
    for i, row in enumerate(rows):
        for j, cell in enumerate(row):
            if isinstance(cell, str) and cell.strip() == label:
                return i, j
    return None


def _report_names(rows: list[tuple]) -> dict[str, tuple[str, str, str]]:
    """``number -> (short name, description, type)`` from the report table, if present."""
    hit = _find(rows, REPORT_HEADER)
    if hit is None:
        return {}
    hi, hj = hit
    out = {}
    for row in rows[hi + 1 :]:
        num = _num(row[hj - 3]) if hj >= 3 else ""
        if not num or not _str(row[hj]):
            break
        out[num] = (_str(row[hj]), _str(row[hj - 1]), _str(row[hj - 2]))
    return out


def program_refs(path: str | Path) -> dict[tuple[str, str], set[str]]:
    """``(report number, COLUMN) -> {test codes}`` from a program sheet's Columns Used."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = next((s for s in PROGRAM_SHEETS if s in wb.sheetnames), None)
        if sheet is None:
            raise DictionaryError(f"{Path(path).name}: no A4A or A4B sheet")
        rows = list(wb[sheet].iter_rows(values_only=True))
    finally:
        wb.close()
    hit = _find(rows, CODE_HEADER)
    if hit is None:
        raise DictionaryError(f"{Path(path).name}: header {CODE_HEADER!r} not found")
    hi, hj = hit
    head = [_str(c) for c in rows[hi]]
    cu = head.index("Columns Used")
    out: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows[hi + 1 :]:
        code = _str(row[hj])
        if not _REF.match(code):
            continue
        for line in _str(row[cu]).splitlines():
            m = _USED.match(line)
            if not m:
                continue
            for col in m.group(2).split(","):
                col = col.strip()
                if re.fullmatch(r"[A-Z][A-Z0-9_]*", col):
                    out[(m.group(1), col)].add(code)
    return out


def _scope(refs: set[str], fraud_codes: set[str]) -> Scope:
    a = any(r not in fraud_codes for r in refs)
    b = any(r in fraud_codes for r in refs)
    return Scope.BOTH if a and b else Scope.A4A if a else Scope.A4B if b else Scope.NONE


def read_workbook(path: str | Path, fraud: str | Path | None = None) -> Dictionary:
    """Read the standard columns (and the programs' Columns Used) into a :class:`Dictionary`."""
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        rows = _rows(wb, COLUMN_SHEETS)
    finally:
        wb.close()
    names = _report_names(rows)
    hit = _find(rows, COLUMN_HEADER)
    if hit is None:
        raise DictionaryError(f"header {COLUMN_HEADER!r} not found")
    hi, hj = hit
    head = [_str(c) for c in rows[hi]]
    idx = {h: i for i, h in enumerate(head)}
    sl, typ, desc = idx["Sl No."], idx["Type"], idx["Report Description"]
    meaning, fmt_i = idx["Meaning"], idx["Format / allowed values"]
    core_i, key_i = idx["Core / Additional"], idx["Key"]

    refs: dict[tuple[str, str], set[str]] = defaultdict(set)
    fraud_codes: set[str] = set()
    sources = [Path(path)] + ([Path(fraud)] if fraud else [])
    for i, src in enumerate(sources):
        for k, v in program_refs(src).items():
            refs[k] |= v
            if i == 1:
                fraud_codes |= v
    aliases = _load_aliases()

    reports: dict[str, dict] = {}
    for row in rows[hi + 1 :]:
        cells = list(row) + [None] * 10
        num, std = _num(cells[sl]), _str(cells[hj])
        if not num or not std:
            continue
        if num not in SLUGS:
            raise DictionaryError(f"unknown report number {num!r} for {std}")
        short, description, kind = names.get(
            num, (DEFAULT_NAMES[num], _str(cells[desc]), _str(cells[typ]))
        )
        rep = reports.setdefault(
            num,
            {
                "name": short,
                "number": num,
                "purpose": kind or _str(cells[typ]),
                "variants": tuple(dict.fromkeys(v for v in (description,) if v and v != short)),
                "columns": [],
            },
        )
        dtype, allowed = parse_format(_str(cells[fmt_i]))
        name = std.lower()
        is_key = _str(cells[key_i]).lower() in ("yes", "y", "key")
        is_core = _str(cells[core_i]).lower() == "core"
        r = refs.get((num, std), set())
        rep["columns"].append(
            ColumnSpec(
                name=name,
                data_type=dtype,
                description=_str(cells[meaning]),
                aliases=tuple(dict.fromkeys([std, *aliases.get(name, ())])),
                required=Required.KEY if is_key else Required.YES if is_core else Required.NO,
                scope=_scope(r, fraud_codes),
                procedure_refs=tuple(sorted(r)),
                pii=name in PII_COLUMNS,
                allowed_values=allowed,
                format=_str(cells[fmt_i]),
            )
        )
    report_names = _load_report_names()
    missing = [n for n in SLUGS if n not in reports]
    if missing:
        raise DictionaryError(f"reports missing from the standard columns: {missing}")
    specs = [
        ReportSpec(
            name=r["name"],
            slug=SLUGS[n],
            number=n,
            purpose=r["purpose"],
            name_variants=tuple(dict.fromkeys(r["variants"] + report_names.get(SLUGS[n], ()))),
            columns=tuple(r["columns"]),
        )
        for n, r in sorted(reports.items(), key=lambda kv: int(kv[0]))
    ]
    specs = _with_client_columns(specs)
    specs += _extension_reports(aliases)
    specs = _with_hints(specs)
    src = Path(path).name + (f" + {Path(fraud).name}" if fraud else "")
    d = Dictionary(source=src, reports=tuple(specs))
    validate(d)
    return d


def _load_aliases() -> dict[str, tuple[str, ...]]:
    if not ALIASES_PATH.exists():
        return {}
    doc = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8")) or {}
    return {k: tuple(v or ()) for k, v in (doc.get("columns") or {}).items()}


def _load_report_names() -> dict[str, tuple[str, ...]]:
    """Client file names for each report (``reports:`` in aliases.yaml), for detection."""
    if not ALIASES_PATH.exists():
        return {}
    doc = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8")) or {}
    return {k: tuple(v or ()) for k, v in (doc.get("reports") or {}).items()}


def _with_client_columns(specs: list[ReportSpec]) -> list[ReportSpec]:
    """Add the client file's additional columns (``client_columns:`` in extensions.yaml).

    In that report a header belongs to the additional column that names it, so the other
    columns there give up the variant (``Stage`` is no longer an asset class variant)."""
    doc = yaml.safe_load(EXTENSIONS_PATH.read_text(encoding="utf-8")) or {}
    extra = doc.get("client_columns") or {}
    unknown = set(extra) - {s.slug for s in specs}
    if unknown:
        raise DictionaryError(f"client_columns for unknown reports: {sorted(unknown)}")
    out = []
    for spec in specs:
        added = []
        for c in extra.get(spec.slug) or []:
            name = c["name"].lower()
            fmt = c.get("format", "Text")
            dtype, allowed = parse_format(fmt)
            added.append(
                ColumnSpec(
                    name=name,
                    data_type=dtype,
                    description=c.get("description", ""),
                    aliases=tuple(dict.fromkeys([c["name"], *(c.get("aliases") or ())])),
                    required=Required.NO,
                    scope=Scope.NONE,
                    pii=name in PII_COLUMNS,
                    allowed_values=allowed,
                    format=fmt,
                    origin="client",
                )
            )
        taken = {k for c in added for k in c.match_keys}
        kept = tuple(
            c.model_copy(
                update={
                    "aliases": tuple(
                        a for a in c.aliases if squash(normalise_header(a)) not in taken
                    )
                }
            )
            for c in spec.columns
        )
        out.append(spec.model_copy(update={"columns": kept + tuple(added)}) if added else spec)
    return out


def _with_hints(specs: list[ReportSpec]) -> list[ReportSpec]:
    """Headers that are only suggested for a column (``suggestions:`` in aliases.yaml)."""
    doc = yaml.safe_load(ALIASES_PATH.read_text(encoding="utf-8")) or {}
    hints = {k: tuple(v or ()) for k, v in (doc.get("suggestions") or {}).items()}
    return [
        s.model_copy(
            update={
                "columns": tuple(
                    c.model_copy(update={"hints": hints[c.name]}) if c.name in hints else c
                    for c in s.columns
                )
            }
        )
        for s in specs
    ]


def _extension_reports(aliases: dict[str, tuple[str, ...]]) -> list[ReportSpec]:
    """Reports the app needs beyond the 11 (``data/extensions.yaml``)."""
    if not EXTENSIONS_PATH.exists():
        return []
    doc = yaml.safe_load(EXTENSIONS_PATH.read_text(encoding="utf-8")) or {}
    out = []
    for r in doc.get("reports") or []:
        cols = []
        for c in r["columns"]:
            dtype, allowed = parse_format(c["format"])
            name = c["name"].lower()
            cols.append(
                ColumnSpec(
                    name=name,
                    data_type=dtype,
                    description=c.get("description", ""),
                    aliases=tuple(dict.fromkeys([c["name"], *aliases.get(name, ())])),
                    required=Required(c.get("required", "N")),
                    scope=Scope(c.get("scope", "Both")),
                    procedure_refs=tuple(c.get("procedure_refs") or ()),
                    pii=name in PII_COLUMNS,
                    allowed_values=allowed,
                    format=c["format"],
                    origin="extension",
                )
            )
        out.append(
            ReportSpec(
                name=r["name"],
                slug=r["slug"],
                number=str(r["number"]),
                purpose=r.get("purpose", ""),
                name_variants=tuple(r.get("name_variants") or ()),
                columns=tuple(cols),
            )
        )
    return out


def validate(d: Dictionary) -> None:
    """Rules the intake relies on.

    * Each alias maps to only one standard column (an additional client column may take over
      a variant, in its own report only).
    * A standard name has one type in every report.
    * Slugs and column names are unique within their scope; every report has a key.
    """
    problems: list[str] = []
    if len(set(d.slugs)) != len(d.slugs):
        problems.append("duplicate report slugs")
    seen: dict[str, ColumnSpec] = {}
    owner: dict[str, str] = {}
    for r in d.reports:
        names = [c.name for c in r.columns]
        if len(set(names)) != len(names):
            problems.append(f"{r.name}: duplicate standard column")
        if not r.key_columns:
            problems.append(f"{r.name}: no Key column")
        local: dict[str, str] = {}
        for c in r.columns:
            first = seen.setdefault(c.name, c)
            if first.data_type != c.data_type:
                problems.append(
                    f"{c.name}: type {c.data_type} in {r.name} vs {first.data_type} elsewhere"
                )
            for k in c.match_keys:
                prev = local.setdefault(k, c.name)
                if prev == c.name and not c.additional:
                    prev = owner.setdefault(k, c.name)
                if prev != c.name:
                    problems.append(f"alias {k!r} maps to both {prev} and {c.name}")
    if problems:
        raise DictionaryError("; ".join(sorted(set(problems))))


def to_yaml(d: Dictionary) -> str:
    """Serialise the dictionary to the committed YAML format."""
    doc = {
        "source": d.source,
        "reports": [
            {
                "name": r.name,
                "number": r.number,
                "slug": r.slug,
                "purpose": r.purpose,
                "name_variants": list(r.name_variants),
                "columns": [
                    {
                        "name": c.name,
                        "data_type": c.data_type.value,
                        "physical_type": c.physical_type,
                        "required": c.required.value,
                        "scope": c.scope.value,
                        "pii": c.pii,
                        "format": c.format,
                        **({"allowed_values": list(c.allowed_values)} if c.allowed_values else {}),
                        "aliases": list(c.aliases),
                        **({"hints": list(c.hints)} if c.hints else {}),
                        "procedure_refs": list(c.procedure_refs),
                        "description": c.description,
                        **({"origin": c.origin} if c.origin != "standard" else {}),
                    }
                    for c in r.columns
                ],
            }
            for r in d.reports
        ],
    }
    header = (
        "# Generated from the BC fee workbooks (A4A Reports & Columns, Columns Used of A4A and\n"
        "# A4B) plus dictionary/data/aliases.yaml and extensions.yaml, by\n"
        "#   bcfee dictionary build --workbook <A4A.xlsx> --fraud <A4B.xlsx>\n"
        "# Do not edit by hand: change the workbook (or the data files) and rebuild.\n"
        "# physical_type is derived (see bcfee.types) and ignored on load.\n"
    )
    return header + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=100)


def write_yaml(d: Dictionary, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_yaml(d), encoding="utf-8")
    return path
