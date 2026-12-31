"""Read a check run back, joined with the catalog and the auditors' dispositions."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from bcfee import review
from bcfee.checks import load_catalog, load_implementation
from bcfee.schemas import CheckStatus, Disposition
from bcfee.storage import Engagement
from bcfee.timeutil import IST


def _eng(e: Engagement | str | Path) -> Engagement:
    return e if isinstance(e, Engagement) else Engagement(Path(e).resolve())


#: Longest path Excel opens. Windows itself stops at 260 characters, and a workspace deep in
#: a client's folders already takes half of that.
MAX_PATH = 218


def export_folder(e: Engagement, run_id: str) -> Path:
    """``exports/run_id=<first 8 characters>``: exports of earlier versions have the full id."""
    return e.root / "exports" / f"run_id={run_id[:8]}"


def new_export(e: Engagement, run_id: str, name: str, suffix: str) -> Path:
    """A path for a new export of a run, stamped with the time: nothing is overwritten."""
    stem = export_folder(e, run_id) / f"{name}_{datetime.now(IST):%Y%m%dT%H%M%S}"
    out, n = stem.with_name(stem.name + suffix), 1
    while out.exists():
        n += 1
        out = stem.with_name(f"{stem.name}-{n}{suffix}")
    return out


def fit(folder: Path, name: str, suffix: str = ".csv") -> Path:
    """``<folder>/<name><suffix>``, the name cut at a word so that the path can be opened."""
    room = max(MAX_PATH - len(str(folder.absolute())) - 1 - len(suffix), 16)
    if len(name) > room:
        cut = name[: room + 1].rsplit(" ", 1)[0] if " " in name[8:room] else name[:room]
        name = cut[:room].rstrip(" -,.")
    out, n = folder / f"{name}{suffix}", 1
    while out.exists():
        n += 1
        out = folder / f"{name[: room - 3]} {n}{suffix}"
    return out


def _reports_text(spec) -> str:
    """The program's reports of a test, saying which ones it runs without."""
    from bcfee.dictionary import load_dictionary

    impl, d = load_implementation(spec), load_dictionary()
    need = (
        None
        if impl is None or impl.requires is None
        else {"portfolio" if "portfolio" in r.split("|") else r for r in impl.requires}
    )
    out = []
    for x in spec.raw.get("reports") or []:
        name = str(x.get("name"))
        text = f"{x.get('number')}. {name}" if str(x.get("number")).isdigit() else name
        try:
            slug = d.report(name).slug
        except KeyError:
            slug = None
        out.append(
            text + (" (if loaded)" if need is not None and slug and slug not in need else "")
        )
    return ", ".join(out)


def list_runs(e: Engagement | str | Path) -> list[dict[str, Any]]:
    """Every run in the Results layer, newest first: ``run_id``, ``created_at``, period."""
    e = _eng(e)
    out = []
    for d in (e.root / "results").glob("run_id=*"):
        if not (d / "check_runs.parquet").exists():
            continue
        m = {}
        if (d / "run.json").exists():
            m = json.loads((d / "run.json").read_text(encoding="utf-8"))
        if not m.get("created_at"):
            t = pq.read_table(d / "check_runs.parquet", columns=["started_at"])
            vals = [v for v in t.column(0).to_pylist() if v is not None]
            m["created_at"] = min(vals).isoformat(timespec="seconds") if vals else ""
        m["run_id"] = d.name.split("=", 1)[1]
        m["checks"] = pq.read_metadata(d / "check_runs.parquet").num_rows
        out.append(m)
    return sorted(out, key=lambda m: m["created_at"], reverse=True)


@dataclass
class RunData:
    run_id: str
    manifest: dict[str, Any]
    check_runs: pa.Table
    exceptions: pa.Table  # status / reviewer / comment filled from the review log
    specs: dict = field(default_factory=dict)

    def exceptions_df(self):
        return self.exceptions.to_pandas()


def load_run(e: Engagement | str | Path, run_id: str | None = None) -> RunData:
    """Load a run (default: the newest) with dispositions applied to its exceptions.

    An exception with no decision has status ``Open``.
    """
    e = _eng(e)
    if run_id is None:
        runs = list_runs(e)
        if not runs:
            raise FileNotFoundError(f"no check runs in {e.root / 'results'}")
        run_id = runs[0]["run_id"]
    d = e.results_dir(run_id)
    manifest = {}
    if (d / "run.json").exists():
        manifest = json.loads((d / "run.json").read_text(encoding="utf-8"))
    runs = pq.read_table(d / "check_runs.parquet")
    exc = pq.read_table(d / "exceptions.parquet")
    disp = review.latest(e)
    con = duckdb.connect()
    try:
        con.register("x", exc)
        con.register("r", disp)
        cols = [c for c in exc.column_names if c not in ("status", "reviewer", "comment")]
        sel = ", ".join(f'x."{c}"' for c in cols)
        exc = con.sql(
            f"""SELECT {sel}, coalesce(r.status, '{Disposition.OPEN.value}') AS status,
                       r.reviewer, r.comment, r.decided_at
                FROM x LEFT JOIN r ON r.check_ref = x.check_ref AND r.entity_id = x.entity_id"""
        ).to_arrow_table()
    finally:
        con.close()
    sheets = tuple(manifest.get("sheets") or ("a4a", "a4b"))
    ran = set(runs.column("check_ref").to_pylist())
    specs = {r: s for r, s in load_catalog(sheets=sheets).items() if r in ran}
    return RunData(run_id, manifest, runs, exc, specs)


_SEV = ("High", "Medium", "Low")


#: What the app, the workbook and the PDF call each program (sheet A4A / A4B of the
#: program workbooks, ``a4a`` / ``a4b`` in the catalog).
PROGRAM_NAMES = {"A4A": "Basic Analytics", "A4B": "Fraud Risk Analytics"}


def program_name(sheet: str | None) -> str:
    return PROGRAM_NAMES.get(str(sheet or "").upper(), str(sheet or ""))


def sample_size(exceptions: int | None) -> int | None:
    """The programs' sample rule: none for no exceptions, all of 1 to 25, 25 of 26 to 250,
    40 above 250."""
    if exceptions is None:
        return None
    if exceptions <= 25:
        return exceptions
    return 25 if exceptions <= 250 else 40


def _columns_text(cols: Any) -> str:
    if isinstance(cols, dict):
        return "; ".join(f"{k}: {', '.join(v)}" for k, v in cols.items())
    return ", ".join(cols or [])


def _conclusion(status: str, exceptions: int, open_: int) -> str:
    """A draft for the Team Conclusion column; the team edits it in the working paper."""
    if status in (CheckStatus.NOT_RUN.value, CheckStatus.NOT_STARTED.value):
        return "Data not received; test not performed."
    if status == CheckStatus.FAILED.value:
        return "Run failed; rerun before concluding."
    if not exceptions:
        return "No exceptions noted."
    if open_ == 0:
        return "All exceptions reviewed; see the Exception register."
    return ""


def check_table(run: RunData) -> list[dict[str, Any]]:
    """One row per test in program order (sheet, then the row in the program workbook): the
    program's columns, the run result, severity and review counts, sample size and a draft
    team conclusion.

    ``review_status`` is *Reviewed* once every exception of a test has a decision other than
    Open; otherwise it is the run status.
    """
    by_ref: dict[str, dict[str, Any]] = {}
    for r in run.check_runs.to_pylist():
        by_ref[r["check_ref"]] = r
    counts: dict[str, dict[str, int]] = {}
    for ref, sev, st in zip(
        run.exceptions.column("check_ref").to_pylist(),
        run.exceptions.column("severity").to_pylist(),
        run.exceptions.column("status").to_pylist(),
        strict=True,
    ):
        c = counts.setdefault(ref, {"High": 0, "Medium": 0, "Low": 0, "open": 0})
        c[sev] = c.get(sev, 0) + 1
        if st == Disposition.OPEN.value:
            c["open"] += 1
    rows = []
    order = sorted(
        run.specs.items(), key=lambda kv: (kv[1].sheet, kv[1].raw.get("source_row") or 0, kv[0])
    )
    for ref, spec in order:
        r = by_ref.get(ref, {})
        c = counts.get(ref, {"High": 0, "Medium": 0, "Low": 0, "open": 0})
        status = r.get("status", CheckStatus.NOT_STARTED.value)
        review_status = status
        if status == CheckStatus.EXCEPTIONS.value and c["open"] == 0:
            review_status = CheckStatus.REVIEWED.value
        raw = spec.raw
        n_exc = r.get("exception_count") or 0
        rows.append(
            {
                "ref": ref,
                "sheet": spec.sheet,
                "program": program_name(spec.sheet),
                "group": spec.group,
                "group_code": raw.get("group_code", ref.split("-", 1)[0]),
                "fee_tests": ", ".join(raw.get("fee_tests") or []),
                "risk": raw.get("risk", ""),
                "title": spec.title,
                "procedure": raw.get("procedure", ""),
                "flag_if": raw.get("flag_if", ""),
                "priority": spec.priority,
                "frequency": raw.get("frequency", ""),
                "assertions": ", ".join(raw.get("assertions") or []),
                "data_source": raw.get("data_source_raw", ""),
                "reports": _reports_text(spec),
                "columns": _columns_text(raw.get("columns")),
                "automation": (spec.judgment or {}).get("automation", ""),
                "judgment_note": (spec.judgment or {}).get("note", ""),
                "run_status": status,
                "status": review_status,
                "population": r.get("population_count"),
                "exceptions": r.get("exception_count"),
                "sample_size": sample_size(r.get("exception_count")) if r else None,
                "high": c["High"],
                "medium": c["Medium"],
                "low": c["Low"],
                "open": c["open"],
                "amount_at_risk": r.get("amount_at_risk"),
                "conclusion": _conclusion(status, n_exc, c["open"]),
                "parameters": r.get("parameters"),
                "runtime_seconds": r.get("runtime_seconds"),
                "message": r.get("message"),
            }
        )
    return rows
