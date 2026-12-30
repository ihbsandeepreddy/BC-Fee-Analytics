"""Auditor tools over an engagement's loaded data: find records, run SQL, watch the machine.

* :func:`sources` / :func:`find_records` - pick a loaded report (or all of them), a column
  and a value, and get the matching rows. Typed data (Silver) or the client's text as
  received (Bronze).
* :func:`run_sql` - a read-only SQL console over the catalog (``silver_*``, ``bronze_*``,
  ``rejects_*`` and the helper views ``v_portfolio``, ``v_fee_compare`` ...).
* :func:`system_status` / :func:`set_engine_limits` - memory and CPU use of the computer and
  of the app, and the limits the data engine works within.

All reads use a read-only DuckDB connection: nothing here can change the data layers.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from bcfee import limits
from bcfee.checks import sql as sqlkit
from bcfee.storage import Engagement, Manifest
from bcfee.storage.catalog import refresh_catalog
from bcfee.types import quote_ident, sql_str

MAX_ROWS = 1_000  # rows sent to the screen; the CSV download has them all
OPS = ("equals", "contains", "starts with", "ends with", "greater than", "less than", "is blank")


def _connect(
    e: Engagement, refresh: bool = False, query: str | None = None
) -> duckdb.DuckDBPyConnection:
    """The catalog with the helper views. Only a ``query`` that names a helper view waits for
    a large book's fee tables (:func:`bcfee.checks.sql.prepare`)."""
    fee = e if query and re.search(r"\bv_", query, re.I) else None
    if fee:
        sqlkit.prepare(fee)
    if refresh or not e.catalog_path.exists():
        refresh_catalog(e)
    from bcfee.storage.catalog import connect_file

    con = limits.apply(connect_file(e.catalog_path, read_only=True))
    sqlkit.install(con, fee)
    return con


def _jsonable(v: Any) -> Any:
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, datetime | date):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.hex()
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: _jsonable(x) for k, x in v.items()}
    return v


# --------------------------------------------------------------------------- find records


def sources(e: Engagement) -> dict[str, Any]:
    """The loaded tables and their columns: ``{"tables": [{name, report, layer, rows,
    columns: [{name, type}]}]}``. Lineage columns (``_load_id`` ...) are left out."""
    import pyarrow.parquet as pq

    from bcfee.dictionary import load_dictionary

    # From the dictionary and the files' headers, not the catalog: a test run or a large
    # book's fee tables hold that for minutes, and this only names tables and columns.
    d = load_dictionary()
    loads = Manifest.read(e).current_loads()
    out = []
    for r in sorted(d.reports, key=lambda r: r.slug):
        heads: dict[str, None] = {}
        for x in loads:
            if x.report == r.slug:
                heads |= dict.fromkeys(pq.read_schema(e.absolute(x.bronze_path)).names)
        for layer, prefix, cols in (
            ("as received", "bronze", [(h, "VARCHAR") for h in heads]),
            ("typed", "silver", [(c.name, c.physical_type) for c in r.columns]),
        ):
            if not cols:
                continue
            out.append(
                {
                    "name": f"{prefix}_{r.slug}",
                    "report": r.name,
                    "slug": r.slug,
                    "layer": layer,
                    "columns": [{"name": n, "type": t} for n, t in cols if not n.startswith("_")],
                }
            )
    out.sort(key=lambda t: t["name"])
    return {"tables": out, "ops": list(OPS)}


def _where(col: str, ctype: str, op: str, value: str) -> str:
    q = quote_ident(col)
    text = f"CAST({q} AS VARCHAR)"
    v = (value or "").strip()
    if op == "is blank":
        return f"({q} IS NULL OR trim({text}) = '')"
    if not v:
        raise ValueError("Enter a value to look for.")
    if op == "contains":
        return f"{text} ILIKE {sql_str('%' + v + '%')}"
    if op == "starts with":
        return f"{text} ILIKE {sql_str(v + '%')}"
    if op == "ends with":
        return f"{text} ILIKE {sql_str('%' + v)}"
    if op in ("greater than", "less than"):
        sign = ">" if op == "greater than" else "<"
        return (
            f"TRY_CAST({q} AS DOUBLE) {sign} TRY_CAST({sql_str(v)} AS DOUBLE)"
            if not (ctype.upper().startswith(("DATE", "TIMESTAMP")))
            else f"{q} {sign} TRY_CAST({sql_str(v)} AS DATE)"
        )
    if op == "equals":
        # Case and surrounding spaces do not matter: LANs and IDs are often keyed loosely.
        return f"upper(trim({text})) = upper({sql_str(v)})"
    raise ValueError(f"operator must be one of: {', '.join(OPS)}")


def find_records(
    e: Engagement, table: str, column: str, op: str, value: str, limit: int = MAX_ROWS
) -> dict[str, Any]:
    """Rows of ``table`` (or ``*`` for every typed table with ``column``) whose ``column``
    matches. Each result block names its table, file and the source row number."""
    con = _connect(e)
    try:
        info = {
            (r[0], r[1]): r[2]
            for r in con.execute(
                "SELECT table_name, column_name, data_type FROM duckdb_columns() "
                "WHERE NOT internal AND (table_name LIKE 'silver_%' OR table_name LIKE 'bronze_%')"
            ).fetchall()
        }
        if table == "*":
            tables = sorted({t for (t, c) in info if c == column and t.startswith("silver_")})
        else:
            tables = [table] if (table, column) in info else []
        if not tables:
            raise ValueError(f"No loaded table has the column {column!r}.")
        blocks, total = [], 0
        for t in tables:
            cond = _where(column, info[(t, column)], op, value)
            n = con.execute(f"SELECT count(*) FROM {quote_ident(t)} WHERE {cond}").fetchall()[0][0]
            if not n:
                continue
            total += n
            cols = [c for (tt, c) in info if tt == t]
            lineage = [c for c in ("_source_file", "_row_no", "_tape_date") if c in cols]
            shown = [c for c in cols if not c.startswith("_")] + lineage
            sel = ", ".join(quote_ident(c) for c in shown)
            rel = con.sql(f"SELECT {sel} FROM {quote_ident(t)} WHERE {cond} LIMIT {int(limit)}")
            blocks.append(
                {
                    "table": t,
                    "matches": n,
                    "columns": rel.columns,
                    "rows": [[_jsonable(v) for v in r] for r in rel.fetchall()],
                }
            )
        return {"total": total, "blocks": blocks, "limit": limit}
    finally:
        con.close()


# --------------------------------------------------------------------------- SQL


_WRITE = re.compile(
    r"\b(insert|update|delete|create|drop|alter|attach|detach|copy|export|import|install|load|"
    r"set|reset|pragma|checkpoint|vacuum|call)\b",
    re.I,
)


def _check_sql(q: str) -> str:
    q = q.strip().rstrip(";").strip()
    if not q:
        raise ValueError("Type a query first.")
    stripped = re.sub(r"'(?:[^']|'')*'", "''", q)
    if ";" in stripped:
        raise ValueError("Run one statement at a time.")
    head = q.split(None, 1)[0].lower()
    if head not in ("select", "with", "from", "describe", "show", "summarize", "values"):
        raise ValueError("Only queries that read data can run here (SELECT, WITH, DESCRIBE ...).")
    if head != "describe" and _WRITE.search(stripped.split(None, 1)[1] if " " in stripped else ""):
        word = _WRITE.search(stripped).group(0).upper()
        raise ValueError(f"{word} is not allowed here: this console only reads data.")
    return q


def sql_schema(e: Engagement) -> dict[str, Any]:
    """Tables and views a query can use, with their columns."""
    con = _connect(e, refresh=True)
    try:
        rows = con.execute(
            "SELECT table_name, column_name, data_type FROM duckdb_columns() "
            "WHERE NOT internal ORDER BY table_name, column_index"
        ).fetchall()
        out: dict[str, list] = {}
        for t, c, ty in rows:
            out.setdefault(t, []).append({"name": c, "type": ty})
        helpers = {
            "v_portfolio", "v_loan", "v_coll", "v_disb", "v_std_aum", "v_fee_recomputed",
            "v_fee_booked", "v_fee_compare", "v_customer", "v_months", "v_complaints",
        }  # fmt: skip
        tables = [
            {"name": t, "kind": "helper" if t in helpers else t.split("_", 1)[0], "columns": cols}
            for t, cols in out.items()
            if t.startswith(("silver_", "bronze_", "rejects_", "v_", "loads"))
        ]
        return {"tables": tables, "examples": EXAMPLES}
    finally:
        con.close()


EXAMPLES = [
    (
        "BC fee: booked vs recomputed",
        "SELECT fee_month, fee_code, recomputed_fee, booked_fee, difference\n"
        "FROM v_fee_compare ORDER BY abs(difference) DESC LIMIT 50",
    ),
    (
        "AUM by month and product",
        "SELECT month, product_type, loans, closing_total, closing_std\n"
        "FROM v_std_aum ORDER BY 1, 2",
    ),
    (
        "Loans over 90 DPD (latest month)",
        "SELECT lan, product_type, branch_code, dpd, closing_pos\n"
        "FROM v_portfolio WHERE month = (SELECT max(month) FROM v_portfolio) AND dpd > 90\n"
        "ORDER BY closing_pos DESC LIMIT 50",
    ),
    (
        "Rows per load",
        "SELECT report, source_name, as_on_date, rows_bronze, rows_silver, rows_rejected\n"
        "FROM loads WHERE is_current ORDER BY report",
    ),
]


def run_sql(e: Engagement, query: str, limit: int = MAX_ROWS) -> dict[str, Any]:
    """Run one read-only query; first ``limit`` rows, the row count and the time taken."""
    q = _check_sql(query)
    con = _connect(e, query=q)
    try:
        t0 = time.perf_counter()
        try:
            rel = con.sql(q)
            cols, types = rel.columns, [str(t) for t in rel.types]
            rows = rel.limit(int(limit) + 1).fetchall()
            n = (
                con.sql(f"SELECT count(*) FROM ({q})").fetchall()[0][0]
                if len(rows) > limit
                else len(rows)
            )
        except duckdb.Error as exc:
            raise ValueError(str(exc).split("\n")[0]) from exc
        return {
            "columns": cols,
            "types": types,
            "rows": [[_jsonable(v) for v in r] for r in rows[:limit]],
            "total": n,
            "seconds": round(time.perf_counter() - t0, 3),
        }
    finally:
        con.close()


def export_sql(e: Engagement, query: str) -> Path:
    """Write the query's full result to ``exports/sql/<stamp>.csv``."""
    q = _check_sql(query)
    out = e.root / "exports" / "sql"
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]
    path = out / f"query_{stamp}.csv"
    con = _connect(e, query=q)
    try:
        try:
            reader = con.sql(q).to_arrow_reader(50_000)
        except duckdb.Error as exc:
            raise ValueError(str(exc).split("\n")[0]) from exc
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(reader.schema.names)
            for batch in reader:
                for r in zip(*(c.to_pylist() for c in batch.columns), strict=True):
                    w.writerow(["" if v is None else v for v in r])
        (out / f"query_{stamp}.sql").write_text(q + "\n", encoding="utf-8")
        return path
    finally:
        con.close()


# --------------------------------------------------------------------------- system


_LIMITS_FILE = Path(os.environ.get("BCFEE_HOME") or Path.home() / ".bcfee") / "engine.json"


def engine_limits() -> dict[str, Any]:
    """The data engine's memory limit and threads (saved for the next start)."""
    return {"memory_limit": limits.MEMORY_LIMIT, "threads": limits.THREADS}


def load_engine_limits() -> None:
    """Apply the saved limits (called when the app starts)."""
    try:
        doc = json.loads(_LIMITS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    try:
        set_engine_limits(doc, save=False)
    except ValueError:
        pass


def set_engine_limits(doc: dict[str, Any], save: bool = True) -> dict[str, Any]:
    total_gb = _memory()["total"] / 1024**3 or 64
    if doc.get("memory_gb") is not None:
        try:
            gb = float(doc["memory_gb"])
        except (TypeError, ValueError) as exc:
            raise ValueError("memory must be a number of GB") from exc
        if not 0.5 <= gb <= max(1.0, total_gb * 0.9):
            raise ValueError(f"memory must be between 0.5 GB and {total_gb * 0.9:.1f} GB")
        limits.MEMORY_LIMIT = f"{gb:g}GB"
    elif doc.get("memory_limit"):
        if not re.fullmatch(r"\d+(\.\d+)?\s*[KMGT]i?B", str(doc["memory_limit"]).strip(), re.I):
            raise ValueError("memory limit must look like 2GB")
        limits.MEMORY_LIMIT = str(doc["memory_limit"]).strip()
    if doc.get("threads") is not None:
        try:
            n = int(doc["threads"])
        except (TypeError, ValueError) as exc:
            raise ValueError("threads must be a whole number") from exc
        limits.THREADS = max(1, min(n, os.cpu_count() or 1))
    if save:
        _LIMITS_FILE.parent.mkdir(parents=True, exist_ok=True)
        _LIMITS_FILE.write_text(json.dumps(engine_limits()), encoding="utf-8")
    return engine_limits()


def _memory() -> dict[str, int]:
    """Physical memory of the computer, in bytes: total and available."""
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(m)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
        return {"total": m.ullTotalPhys, "available": m.ullAvailPhys}
    try:
        info = {}
        for line in Path("/proc/meminfo").read_text().splitlines():
            k, v = line.split(":", 1)
            info[k] = int(v.split()[0]) * 1024
        return {"total": info["MemTotal"], "available": info.get("MemAvailable", 0)}
    except (OSError, KeyError, ValueError):
        return {"total": 0, "available": 0}


def _process_memory() -> int:
    """Memory the app's own process holds (working set / resident), in bytes."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        c = PMC()
        c.cb = ctypes.sizeof(c)
        k32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return int(c.WorkingSetSize)
    try:
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        return 0


_CPU_LAST: dict[str, tuple[float, float]] = {}


def _cpu_times() -> tuple[float, float, float]:
    """(idle, total) seconds for the whole computer and this process's CPU seconds."""
    proc = sum(os.times()[:2])
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        idle, kern, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(
            ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)
        )

        def sec(ft) -> float:
            return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7

        return sec(idle), sec(kern) + sec(user), proc  # kernel time includes idle
    try:
        parts = [float(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
        tick = os.sysconf("SC_CLK_TCK")
        return (parts[3] + parts[4]) / tick, sum(parts) / tick, proc
    except (OSError, ValueError):
        return 0.0, 0.0, proc


def system_status(workspace: Path | None = None) -> dict[str, Any]:
    """Memory and CPU now, the app's share, the engine limits and the spill space in use."""
    mem = _memory()
    idle, total, proc = _cpu_times()
    now = time.monotonic()
    last = _CPU_LAST.get("sys")
    cpu = app_cpu = None
    if last:
        (l_idle, l_total, l_proc, l_now) = last
        dt = total - l_total
        if dt > 0:
            cpu = round(max(0.0, min(100.0, (1 - (idle - l_idle) / dt) * 100)), 1)
        wall = now - l_now
        if wall > 0:
            app_cpu = round(min(100.0, (proc - l_proc) / wall / (os.cpu_count() or 1) * 100), 1)
    _CPU_LAST["sys"] = (idle, total, proc, now)
    spill = 0
    if workspace and Path(workspace).is_dir():
        for d in Path(workspace).glob("*/.tmp"):
            spill += sum(f.stat().st_size for f in d.rglob("*") if f.is_file())
    return {
        "memory_total": mem["total"],
        "memory_available": mem["available"],
        "memory_used_pct": round((1 - mem["available"] / mem["total"]) * 100, 1)
        if mem["total"]
        else None,
        "app_memory": _process_memory(),
        "cpu_pct": cpu,
        "app_cpu_pct": app_cpu,
        "cpus": os.cpu_count(),
        "limits": engine_limits(),
        "spill_bytes": spill,
        "duckdb": duckdb.__version__,
        "time": datetime.now().isoformat(timespec="seconds"),
    }


def clear_spill(workspace: Path) -> int:
    """Delete the engine's leftover overflow files (``<engagement>/.tmp``); bytes freed."""
    freed = 0
    for d in Path(workspace).glob("*/.tmp"):
        for f in d.rglob("*"):
            if f.is_file():
                try:
                    n = f.stat().st_size
                    f.unlink()
                    freed += n
                except OSError:
                    pass  # in use by a running load
    return freed
