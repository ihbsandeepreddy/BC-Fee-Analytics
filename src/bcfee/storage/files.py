"""Which loaded files a run uses, and the disk space of the ones nothing uses.

A report may have one file per month. Two files that cover the same month would count its
loans twice, so :func:`clashes` finds them before a run. Rebuilding a load or replacing a
file leaves the earlier copy on disk: :func:`drop_old_versions` removes earlier versions of
a load's typed data (they can always be rebuilt), and :func:`free_space` removes, on the
auditor's request, everything no current load refers to. The manifest keeps every record.
"""

from __future__ import annotations

import os
import stat
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from bcfee.storage.engagement import Engagement
from bcfee.storage.manifest import LoadRecord, Manifest
from bcfee.types import sql_str

#: Reports that hold the whole book of each month: a month may come from one file only.
SNAPSHOTS = ("portfolio", "customer_master")
#: The date that places a record of each report in the period.
PERIOD_DATE = {
    "portfolio": "report_month",
    "customer_master": "customer_creation_date",
    "disbursements": "disbursement_date",
    "collections": "receipt_date",
    "loan_events": "event_date",
    "charges": "charge_date",
    "accounts_opened": "account_opening_date",
    "cash_transactions": "transaction_date",
    "insurance": "insurance_date",
    "scheme_enrolments": "scheme_date",
    "complaints": "complaint_date",
    "fee_ledger": "fee_month",
    "control_totals": "report_month",
}
#: Registers of what happened in a period: two files of one month count the same rows twice.
REGISTERS = (
    "disbursements", "collections", "charges", "accounts_opened", "cash_transactions",
    "insurance", "scheme_enrolments",
)  # fmt: skip
#: Share of a file's rows from which a month counts as one of the file's months: below it
#: the rows are late or early entries of its other months.
MAIN_MONTH = 0.05


def month_column(report: str) -> str:
    """The column that says which month a row of ``report`` is for."""
    return "report_month" if report in SNAPSHOTS else PERIOD_DATE[report]


def month_rows(e: Engagement, silver_path: str, report: str = "portfolio") -> dict[str, int]:
    """Rows of a typed file per month end (``YYYY-MM-DD``), as the tests see the months.
    Rows of a register with no date are left out."""
    column = month_column(report)
    src = f"read_parquet({sql_str(str(e.absolute(silver_path)))}, hive_partitioning=false)"
    con = duckdb.connect()
    try:
        have = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM {src}").fetchall()}
        if report in SNAPSHOTS:
            day = f"coalesce({column}, _tape_date)" if column in have else "_tape_date"
        elif column in have:
            day = column
        else:
            return {}
        rows = con.execute(
            f"SELECT last_day({day}) AS m, count(*) FROM {src} GROUP BY 1 ORDER BY 1"
        ).fetchall()
    finally:
        con.close()
    return {m.isoformat(): n for m, n in rows if m}


def months(e: Engagement, r: LoadRecord) -> dict[str, int]:
    """Rows of a load per month. Loads made before these were recorded are read."""
    if r.months or not r.silver_path:
        return r.months
    return month_rows(e, r.silver_path, r.report)


def main_months(e: Engagement, r: LoadRecord) -> list[str]:
    """The months a load is for: every month of a whole-book file, and the months of a
    register without the few late or early rows."""
    rows = months(e, r)
    if r.report in SNAPSHOTS:
        return list(rows)
    return [m for m, n in rows.items() if n >= MAIN_MONTH * sum(rows.values())]


def clashes(e: Engagement, loads: list[LoadRecord]) -> list[dict]:
    """Files among ``loads`` that would count the same rows twice: the same bytes loaded
    under two dates, or two files of a whole book or a register covering one month."""
    out: list[dict] = []
    seen: dict[tuple[str, str], LoadRecord] = {}
    for r in loads:
        first = seen.setdefault((r.report, r.sha256), r)
        if first is not r:
            out.append({"kind": "same_file", "report": r.report, "month": None,
                        "load_ids": [first.load_id, r.load_id]})  # fmt: skip
    twice = {i for c in out for i in c["load_ids"][1:]}
    by_month: dict[tuple[str, str], list[str]] = {}
    for r in loads:
        if r.report in (*SNAPSHOTS, *REGISTERS) and r.load_id not in twice:
            for m in main_months(e, r):
                by_month.setdefault((r.report, m), []).append(r.load_id)
    out += [
        {"kind": "same_month", "report": rep, "month": m, "load_ids": ids}
        for (rep, m), ids in sorted(by_month.items())
        if len(ids) > 1
    ]
    return out


def use_only(e: Engagement, load_ids: list[str]) -> bool:
    """Use exactly these of the engagement's current loads; the others are left out until
    they are chosen again. Returns whether anything changed."""
    m = Manifest.read(e)
    kept = {r.load_id: r for r in m.kept_loads()}
    unknown = set(load_ids) - set(kept)
    if unknown:
        raise ValueError("A chosen file was replaced or removed. Open Run tests again.")
    changed = [r for i, r in kept.items() if r.included != (i in set(load_ids))]
    for r in changed:
        r.included = not r.included
    if changed:
        m.write(e)
    return bool(changed)


def changed(e: Engagement, run: dict) -> bool:
    """Whether the files in use are not the ones a run (its ``run.json``) read."""
    if "loads" not in run:
        return False
    now = {r.load_id: r.silver_version for r in Manifest.read(e).current_loads()
           if r.status == "silver"}  # fmt: skip
    then = {x["load_id"]: x.get("silver_version") for x in run["loads"]}
    return now.keys() != then.keys() or any(v and v != now[i] for i, v in then.items())


def _paths(r: LoadRecord) -> list[str]:
    own = (r.landing_path, r.bronze_path, r.silver_path, r.rejects_path)
    return [p for p in own if p]


def size(e: Engagement, r: LoadRecord) -> int:
    """Bytes on disk of one load: the file as received and the data made from it."""
    return sum(_size(e.absolute(p)) for p in _paths(r))


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except OSError:
        return 0


def _remove(p: Path) -> int:
    """Delete a file; 0 if it is in use (Windows), to be tried again next time."""
    n = _size(p)
    try:
        p.unlink()
    except PermissionError:
        try:  # files as received are kept read-only
            os.chmod(p, stat.S_IWUSR | stat.S_IRUSR)
            p.unlink()
        except OSError:
            return 0
    except OSError:
        return 0
    return n


def drop_old_versions(e: Engagement) -> int:
    """Delete earlier versions of the typed data of loads that were rebuilt since."""
    freed = 0
    for r in Manifest.read(e).kept_loads():
        if not r.silver_path:
            continue
        keep = {e.absolute(p) for p in _paths(r)}
        for folder in (
            e.partition_dir("silver", r.report, r.as_on_date),
            e.rejects_dir(r.report, r.as_on_date),
        ):
            for p in folder.glob(f"part-{r.load_id}*.parquet"):
                if p not in keep:
                    freed += _remove(p)
    return freed


def unused(e: Engagement) -> list[Path]:
    """Files in the data layers that no current load refers to. Not while a load runs: its
    files are only recorded at the end."""
    keep = {e.absolute(p) for r in Manifest.read(e).kept_loads() for p in _paths(r)}
    return [
        p
        for layer in ("landing", "bronze", "silver")
        for p in (e.root / layer).rglob("*")
        if p.is_file() and p not in keep
    ]


def free_space(e: Engagement) -> int:
    """Delete the files no current load refers to; the records of replaced loads stay,
    marked with the date. Returns the bytes freed."""
    freed = sum(_remove(p) for p in unused(e))
    m = Manifest.read(e)
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    for r in m.loads:
        if not r.current and r.removed_at is None and not e.absolute(r.bronze_path).exists():
            r.removed_at = now
    m.write(e)
    return freed


def month_name(m: str | date) -> str:
    return (date.fromisoformat(m) if isinstance(m, str) else m).strftime("%b %Y")
