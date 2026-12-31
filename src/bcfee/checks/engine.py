"""The check runner (blueprint module M6).

A run:

1. **Readiness.** Each check's required reports (``-- requires:`` or the spec's report list
   reports) must have a current Silver load, else the check is *Not run, data not
   received*. A check with no implementation file yet is *Not started*.
2. **Plan.** Checks run in ``builds_on`` order (DBR-05, DBR-06 and FEF-10 after the tests
   whose exceptions they read through ``v_run_exceptions``).
3. **Execute.** SQL runs on the engagement catalog (Silver views plus the helper views of
   :mod:`bcfee.checks.sql`); Python checks get a :class:`RunContext`.
4. **Write.** Exceptions and one summary row per check go to
   ``results/run_id=<uuid>/exceptions.parquet`` and ``check_runs.parquet``
   (``bcfee.schemas.EXCEPTIONS_SCHEMA`` / ``CHECK_RUNS_SCHEMA``), with ``run.json``: the
   period, the code version and every client file (SHA-256) the run read.
"""

from __future__ import annotations

import json
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from bcfee import __version__, limits
from bcfee.checks import sql as sqlkit
from bcfee.checks.catalog import CheckSpec, Implementation, checks_dir, load_catalog
from bcfee.checks.catalog import load_implementation as _load_impl
from bcfee.checks.raw import DataNotAvailable
from bcfee.dictionary import Dictionary, load_dictionary
from bcfee.schemas import CHECK_RUNS_SCHEMA, EXCEPTIONS_SCHEMA, CheckStatus, Severity
from bcfee.storage import Engagement, open_catalog
from bcfee.storage.parquet import COMPRESSION, COMPRESSION_LEVEL, LayerWriteError
from bcfee.types import quote_ident

_KNOWN = {
    "entity_id",
    "entity_type",
    "severity",
    "amount_at_risk",
    "expected",
    "actual",
    "difference",
    "as_on_date",
    "source_report",
    "source_load_id",
    "source_row_no",
}


@dataclass
class RunContext:
    """What a check sees: the catalog connection, the period and its parameters."""

    con: duckdb.DuckDBPyConnection
    engagement: Engagement
    period_start: date
    period_end: date
    as_on_date: date | None
    prev_tape: date | None
    tapes: list[date]
    params: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    # Results of the checks already run in this run, by ref (for checks that build on ALL).
    results: dict[str, Any] = field(default_factory=dict)

    def values(self) -> dict[str, Any]:
        return {
            "period_start": self.period_start,
            "period_end": self.period_end,
            "as_on_date": self.as_on_date,
            "prev_tape": self.prev_tape,
            **self.settings,
            **self.params,
        }

    def sql(self, text: str) -> str:
        return sqlkit.render(text, self.values())

    def query(self, text: str) -> pa.Table:
        """Run SQL (placeholders rendered) and return the full result."""
        return self.con.sql(self.sql(text)).to_arrow_table()


@dataclass
class CheckResult:
    ref: str
    status: CheckStatus
    exceptions: pa.Table | None
    population: int | None
    params: dict[str, Any]
    started_at: datetime
    runtime: float
    message: str | None = None
    #: Exceptions found and their amount, where the list keeps only the first of them.
    found: int | None = None
    amount: Decimal | None = None

    @property
    def exception_count(self) -> int:
        if self.found is not None:
            return self.found
        return 0 if self.exceptions is None else self.exceptions.num_rows


@dataclass
class RunSummary:
    run_id: str
    results: dict[str, CheckResult]
    results_dir: Path | None

    def by_status(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for r in self.results.values():
            out[r.status.value] = out.get(r.status.value, 0) + 1
        return out

    def flagged(self, ref: str) -> set[str]:
        r = self.results.get(ref)
        if r is None or r.exceptions is None:
            return set()
        return set(r.exceptions.column("entity_id").to_pylist())


# --------------------------------------------------------------------------- readiness


def _received(con: duckdb.DuckDBPyConnection) -> set[str]:
    rows = con.execute(
        "SELECT DISTINCT report FROM loads WHERE is_current AND status = 'silver'"
    ).fetchall()
    return {r[0] for r in rows}


def received_columns(e: Engagement) -> dict[str, set[str]]:
    """Per report, the standard columns that at least one current load supplied."""
    from bcfee import categories
    from bcfee.intake.mapping import loaded_columns
    from bcfee.storage import Manifest

    out: dict[str, set[str]] = {}
    for r in Manifest.read(e).current_loads():
        if r.status == "silver":
            got = set(loaded_columns(r.mapping)) - set(r.blank_columns)
            # Standard categories read from another column of the file, as the auditor mapped.
            got |= {std for src, std in categories.filled(e, r.report) if src in got}
            out.setdefault(r.report, set()).update(got)
    return out


def missing_columns(spec: CheckSpec, d: Dictionary, got: dict[str, set[str]]) -> list[str]:
    """The program's "Columns Used" that no loaded file supplied (``report: column``). The
    check still runs (those columns are blank); the run note names them."""
    out: list[str] = []
    cols_used = spec.raw.get("columns") if isinstance(spec.raw.get("columns"), dict) else {}
    for name, cols in cols_used.items():
        try:
            rep = d.report(name)
        except KeyError:
            continue
        known = {c.name for c in rep.columns}
        have = got.get(rep.slug, set())
        if rep.slug == "disbursements" and not have:
            have = got.get("portfolio", set())  # v_disb takes them from there
        out += [f"{rep.name}: {c}" for c in cols or [] if c in known and c not in have]
    return out


def lacking_columns(
    spec: CheckSpec, impl: Implementation, need: list[str], d: Dictionary, got: dict[str, set[str]]
) -> list[str]:
    """Columns without which a clean result would mean nothing: the ``-- needs:`` columns of
    the test, and the Key columns it uses of the reports it requires (the period aside: the
    as-on date stands in for it)."""
    from bcfee.intake.pipeline import PERIOD_KEYS

    out = [n for n in impl.needs if n.partition(".")[2] not in got.get(n.partition(".")[0], set())]
    cols_used = spec.raw.get("columns") if isinstance(spec.raw.get("columns"), dict) else {}
    for name, cols in cols_used.items():
        try:
            rep = d.report(name)
        except KeyError:
            continue
        if rep.slug in need:
            keys = set(rep.key_columns) - PERIOD_KEYS - got.get(rep.slug, set())
            out += [f"{rep.slug}.{c}" for c in cols or [] if c in keys]
    return list(dict.fromkeys(out))


def empty_columns(con: duckdb.DuckDBPyConnection, impl: Implementation) -> list[str]:
    """The ``-- needs:`` columns with no value on any row: received, but nothing to test."""
    out = []
    for n in impl.needs:
        report, _, column = n.partition(".")
        got = con.execute(
            f"SELECT 1 FROM silver_{report} WHERE {quote_ident(column)} IS NOT NULL LIMIT 1"
        ).fetchall()
        if not got:
            out.append(n)
    return out


def required_reports(spec: CheckSpec, impl: Implementation | None, d: Dictionary) -> list[str]:
    """Report slugs a check needs. ``-- requires:`` wins; else the spec's reports. An entry
    ``a|b`` is met by any of its reports."""
    if impl is not None and impl.requires is not None:
        return list(impl.requires)
    out: list[str] = []
    for r in spec.reports:
        name = r.get("name") if isinstance(r, dict) else r
        if not name or name == "ALL":
            continue
        try:
            slug = d.report(name).slug
        except KeyError:
            continue  # sources outside report list (system screens, collateral register ...)
        if slug not in out:
            out.append(slug)
    return out


def plan(specs: dict[str, CheckSpec]) -> list[str]:
    """Refs in dependency order (``builds_on``), stable by sheet then ref otherwise."""
    order: list[str] = []
    seen: set[str] = set()

    def visit(ref: str, stack: tuple[str, ...] = ()) -> None:
        if ref in seen or ref not in specs:
            return
        if ref in stack:
            raise ValueError(f"builds_on cycle: {' -> '.join(stack + (ref,))}")
        deps = specs[ref].builds_on
        if "ALL" in deps:
            deps = [r for r in specs if r != ref and "ALL" not in specs[r].builds_on]
        for dep in deps:
            visit(dep, stack + (ref,))
        seen.add(ref)
        order.append(ref)

    for ref in sorted(specs, key=lambda r: (specs[r].sheet, r)):
        visit(ref)
    return order


# --------------------------------------------------------------------------- execution


def _context(
    con: duckdb.DuckDBPyConnection,
    e: Engagement,
    period_start: date | None,
    period_end: date | None,
) -> RunContext:
    tapes = [r[0] for r in con.execute("SELECT tape FROM v_tapes ORDER BY tape").fetchall()]
    if not tapes:
        tapes = [
            r[0]
            for r in con.execute(
                "SELECT DISTINCT as_on_date FROM loads WHERE is_current ORDER BY 1"
            ).fetchall()
        ]
    from bcfee import settings

    # Default period: the financial year in the settings, up to the latest tape in it (a
    # quarterly limited review ends at the quarter's tape), the same period the workbook,
    # the fee schedule and the PDF show.
    st = settings.load_settings(e)
    fy_start, fy_end = st["fy_start"], st["fy_end"]
    in_fy = [t for t in tapes if fy_start <= t <= fy_end]
    end = period_end or (in_fy[-1] if in_fy else tapes[-1] if tapes else fy_end)
    start = period_start or (fy_start if fy_start <= end else end.replace(day=1))
    in_period = [t for t in tapes if t <= end]
    as_on = in_period[-1] if in_period else None
    prev = in_period[-2] if len(in_period) > 1 else None
    return RunContext(con, e, start, end, as_on, prev, tapes, settings=settings.sql_params(e))


def _to_table(con: duckdb.DuckDBPyConnection, out: Any) -> pa.Table:
    if isinstance(out, pa.Table):
        return out
    if isinstance(out, duckdb.DuckDBPyRelation):
        return out.to_arrow_table()
    if hasattr(out, "to_arrow") and not isinstance(out, str):  # polars
        return out.to_arrow()
    if hasattr(out, "columns") and hasattr(out, "to_dict"):  # pandas
        return pa.Table.from_pandas(out, preserve_index=False)
    raise TypeError(f"unsupported check output {type(out).__name__}")


def _severity_sql(rules: dict[str, str]) -> str:
    parts = [
        f"WHEN ({rules[lvl]}) THEN '{Severity[lvl.upper()].value}'"
        for lvl in ("high", "medium", "low")
        if rules.get(lvl)
    ]
    return f"CASE {' '.join(parts)} ELSE 'Medium' END" if parts else "'Medium'"


#: Most exceptions listed for one test (an Excel sheet holds no more). A test that finds
#: more counts them all and lists the most severe, largest first.
LIST_ROWS = 1_000_000


def _normalise(
    con: duckdb.DuckDBPyConnection,
    raw: pa.Table | None,
    run_id: str,
    spec: CheckSpec,
    impl: Implementation,
    source_report: str | None,
    as_on: date | None,
) -> tuple[pa.Table, int, Decimal | None]:
    """The exceptions of a check in the results layout, how many it found and their amount.
    Its output is ``raw``, or the temp table ``_check_sql`` (which may exceed memory)."""
    name = "_check_sql" if raw is None else "_check_out"
    if raw is not None:
        con.register(name, raw)
    try:
        cols = [r[0] for r in con.execute(f"DESCRIBE {name}").fetchall()]
        if "entity_id" not in cols:
            raise ValueError("check output has no entity_id column")

        def col(c: str, default: str = "NULL") -> str:
            return f'"{c}"' if c in cols else default

        amt_default = (
            f'"{spec.amount_at_risk}"'
            if spec.amount_at_risk and spec.amount_at_risk in cols
            else "NULL"
        )
        extra = [c for c in cols if c not in _KNOWN and c != spec.amount_at_risk]
        if spec.amount_at_risk in cols and spec.amount_at_risk not in _KNOWN:
            extra.append(spec.amount_at_risk)
        details = (
            "to_json(struct_pack(" + ", ".join(f'"{c}" := "{c}"' for c in extra) + "))::VARCHAR"
            if extra
            else "NULL"
        )
        rules = {**impl.severity, **spec.severity}
        add_amt = "" if "amount_at_risk" in cols else f", {amt_default} AS amount_at_risk"
        q = f"""
        WITH b AS (SELECT *{add_amt} FROM {name})
        SELECT {sqlkit.literal(run_id)} AS run_id,
               {sqlkit.literal(spec.ref)} AS check_ref,
               CAST({col("entity_type", sqlkit.literal(spec.entity))} AS VARCHAR) AS entity_type,
               CAST("entity_id" AS VARCHAR) AS entity_id,
               coalesce(CASE WHEN CAST({col("severity")} AS VARCHAR) IN ('High','Medium','Low')
                             THEN CAST({col("severity")} AS VARCHAR) END,
                        {_severity_sql(rules)}) AS severity,
               TRY_CAST(amount_at_risk AS DECIMAL(18,2)) AS amount_at_risk,
               CAST({col("expected")} AS VARCHAR) AS expected,
               CAST({col("actual")} AS VARCHAR) AS actual,
               TRY_CAST({col("difference")} AS DECIMAL(18,2)) AS difference,
               {details} AS details,
               TRY_CAST({col("as_on_date", sqlkit.literal(as_on))} AS DATE) AS as_on_date,
               CAST({col("source_report", sqlkit.literal(source_report))} AS VARCHAR)
                 AS source_report,
               CAST({col("source_load_id")} AS VARCHAR) AS source_load_id,
               TRY_CAST({col("source_row_no")} AS BIGINT) AS source_row_no,
               CAST(NULL AS VARCHAR) AS status,
               CAST(NULL AS VARCHAR) AS reviewer,
               CAST(NULL AS VARCHAR) AS comment
        FROM b WHERE "entity_id" IS NOT NULL
        """
        found = con.execute(f"SELECT count(entity_id) FROM {name}").fetchall()[0][0]
        amount = None
        if found > LIST_ROWS:
            amount = con.execute(f"SELECT sum(amount_at_risk) FROM ({q})").fetchall()[0][0]
            rank = "CASE severity WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END"
            q = f"SELECT * FROM ({q}) ORDER BY {rank}, abs(amount_at_risk) DESC NULLS LAST"
            q += f" LIMIT {LIST_ROWS}"
        t = con.sql(q).to_arrow_table()
    finally:
        if raw is None:
            con.execute(f"DROP TABLE {name}").fetchall()
        else:
            con.unregister(name)
    return t.cast(EXCEPTIONS_SCHEMA), found, amount


def run_check(
    ctx: RunContext,
    spec: CheckSpec,
    impl: Implementation,
    run_id: str,
    source_report: str | None,
    overrides: dict[str, Any] | None = None,
) -> CheckResult:
    started = datetime.now(UTC).replace(tzinfo=None)
    t0 = time.perf_counter()
    params = {**impl.params}
    params.update({k: v for k, v in spec.param_defaults().items() if v is not None})
    params.update(overrides or {})
    for k in spec.params:
        params.setdefault(k, None)
    ctx.params = params
    try:
        if impl.kind == "sql":
            raw = None
            text = ctx.sql(impl.sql or "").strip().rstrip(";")
            ctx.con.execute(f"CREATE OR REPLACE TEMP TABLE _check_sql AS {text}").fetchall()
        else:
            out = impl.module.run(ctx)
            raw = ctx.query(out) if isinstance(out, str) else _to_table(ctx.con, out)
        exc, found, amount = _normalise(
            ctx.con, raw, run_id, spec, impl, source_report, ctx.as_on_date
        )
        pop = None
        if impl.population:
            pop = ctx.con.execute(ctx.sql(impl.population)).fetchall()[0][0]
        elif source_report:
            pop = ctx.con.execute(f"SELECT count(*) FROM silver_{source_report}").fetchall()[0][0]
        status = CheckStatus.EXCEPTIONS if exc.num_rows else CheckStatus.NO_EXCEPTIONS
        took = time.perf_counter() - t0
        res = CheckResult(spec.ref, status, exc, pop, params, started, took)
        if found > exc.num_rows:
            res.found, res.amount = found, amount
            res.message = (
                f"{found:,} exceptions found. The list keeps the {exc.num_rows:,} most severe "
                "and largest; the count and amount cover all of them"
            )
        return res
    except DataNotAvailable as err:
        return CheckResult(
            spec.ref,
            CheckStatus.NOT_RUN,
            None,
            None,
            params,
            started,
            time.perf_counter() - t0,
            str(err),
        )
    except Exception as err:  # a failing check must not stop the run
        msg = f"{type(err).__name__}: {err}\n{traceback.format_exc(limit=3)}"
        return CheckResult(
            spec.ref,
            CheckStatus.FAILED,
            None,
            None,
            params,
            started,
            time.perf_counter() - t0,
            msg[:4000],
        )


def _run_in_memory(ctx: RunContext, *args) -> CheckResult:
    """:func:`run_check`, again with fewer threads if it ran out of memory: each thread holds
    its own share of the rows, and one per processor may be too many for a full book."""
    res = run_check(ctx, *args)
    for n in (4, 1):
        if not (res.message or "").startswith("OutOfMemoryException") or n >= limits.THREADS:
            continue
        ctx.con.execute(f"SET threads = {n}").fetchall()
        try:
            res = run_check(ctx, *args)
        finally:
            ctx.con.execute(f"SET threads = {int(limits.THREADS)}").fetchall()
    return res


def _json_default(v: Any) -> Any:
    if isinstance(v, date | datetime):
        return v.isoformat()
    if isinstance(v, Decimal):
        return str(v)
    return str(v)


def _run_manifest(e: Engagement, run_id: str, ctx: RunContext, sheets, refs) -> dict:
    """``run.json``: what the run covered, which client files it read and the categories."""
    from bcfee.categories import saved
    from bcfee.storage import Manifest

    loads = [
        {
            "load_id": r.load_id,
            "report": r.report,
            "as_on_date": r.as_on_date.isoformat(),
            "source_name": r.source_name,
            "sha256": r.sha256,
            "rows_silver": r.rows_silver,
            "rows_rejected": r.rows_rejected,
            "silver_version": r.silver_version,
            "months": r.months,
        }
        for r in Manifest.read(e).current_loads()
        if r.status == "silver"
    ]
    left_out = [
        {"load_id": r.load_id, "report": r.report, "as_on_date": r.as_on_date.isoformat(),
         "source_name": r.source_name}
        for r in Manifest.read(e).kept_loads()
        if r.status == "silver" and not r.included
    ]  # fmt: skip
    return {
        "run_id": run_id,
        "engagement": e.root.name,
        "created_at": datetime.now(UTC).replace(tzinfo=None).isoformat(timespec="seconds"),
        "period_start": ctx.period_start.isoformat() if ctx.period_start else None,
        "period_end": ctx.period_end.isoformat() if ctx.period_end else None,
        "as_on_date": ctx.as_on_date.isoformat() if ctx.as_on_date else None,
        # the tape period-on-period analytics compared with (a period closing when periods
        # are set on the settings screen)
        "prev_tape": ctx.prev_tape.isoformat() if ctx.prev_tape else None,
        "sheets": list(sheets),
        "refs": list(refs) if refs else None,
        "code_version": __version__,
        "categories": saved(e),
        "loads": loads,
        "left_out": left_out,
    }


def _write(
    e: Engagement, run_id: str, results: dict[str, CheckResult], manifest: dict | None = None
) -> Path:
    out = e.results_dir(run_id)
    if out.exists():
        raise LayerWriteError(f"{out} already exists; results are written once")
    out.mkdir(parents=True)
    if manifest is not None:
        (out / "run.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    tables = [r.exceptions for r in results.values() if r.exceptions is not None]
    exc = pa.concat_tables(tables) if tables else EXCEPTIONS_SCHEMA.empty_table()
    rows = []
    for r in results.values():
        amt = None
        if r.amount is not None:
            amt = r.amount
        elif r.exceptions is not None and r.exceptions.num_rows:
            vals = [v for v in r.exceptions.column("amount_at_risk").to_pylist() if v is not None]
            amt = sum(vals, Decimal("0")) if vals else None
        rows.append(
            {
                "run_id": run_id,
                "check_ref": r.ref,
                "status": r.status.value,
                "population_count": r.population,
                "exception_count": r.exception_count if r.exceptions is not None else None,
                "amount_at_risk": amt,
                "parameters": json.dumps(r.params, default=_json_default, sort_keys=True),
                "started_at": r.started_at,
                "runtime_seconds": round(r.runtime, 4),
                "code_version": __version__,
                "message": r.message,
            }
        )
    runs = pa.Table.from_pylist(rows, schema=CHECK_RUNS_SCHEMA)
    for name, t in (("exceptions", exc), ("check_runs", runs)):
        pq.write_table(
            t,
            out / f"{name}.parquet",
            compression=COMPRESSION,
            compression_level=COMPRESSION_LEVEL,
        )
    return out


def _share_exceptions(con: duckdb.DuckDBPyConnection, results: dict[str, CheckResult]) -> None:
    """Expose the exceptions found so far as ``v_run_exceptions`` (for DBR-05, DBR-06, FEF-10)."""
    tables = [r.exceptions for r in results.values() if r.exceptions is not None]
    con.register("v_run_exceptions", pa.concat_tables(tables))


def run_checks(
    engagement: Engagement | str | Path,
    refs: list[str] | None = None,
    *,
    sheets: tuple[str, ...] = ("a4a", "a4b"),
    period_start: date | None = None,
    period_end: date | None = None,
    params: dict[str, dict[str, Any]] | None = None,
    period_tapes: list[date] | None = None,
    catalog_root: Path | None = None,
    write: bool = True,
    dictionary: Dictionary | None = None,
    progress: Callable[[int, int, str], None] | None = None,
) -> RunSummary:
    """Run the catalog (or ``refs``) over an engagement and write the Results layer.

    ``params`` overrides parameters per check: ``{"AC-05": {"tolerance_abs": 5}}``.
    ``period_tapes`` are the closing tapes of the review periods (see
    :func:`bcfee.settings.periods`): when given, analytics that compare a tape with the
    previous one compare period closings (``v_tapes`` and ``prev_tape`` follow them).
    ``progress(done, total, ref)`` is called before each check (for progress bars).
    """
    e = engagement if isinstance(engagement, Engagement) else Engagement(Path(engagement).resolve())
    d = dictionary or load_dictionary()
    root = Path(catalog_root or checks_dir())
    specs = load_catalog(root, sheets)
    if refs:
        missing = [r for r in refs if r not in specs]
        if missing:
            raise KeyError(f"unknown check refs: {', '.join(missing)}")
        specs = {r: specs[r] for r in refs}
    run_id = str(uuid.uuid4())
    if progress:
        progress(0, len(specs), "preparation of the fee tables")
    sqlkit.prepare(e)
    con = open_catalog(e, d, read_only=True)  # checks write only TEMP objects
    try:
        sqlkit.install(con, e)
        con.register("v_run_exceptions", EXCEPTIONS_SCHEMA.empty_table())
        ctx = _context(con, e, period_start, period_end)
        received = _received(con)
        got_cols = received_columns(e)
        results: dict[str, CheckResult] = {}
        ctx.results = results
        order = plan(specs)
        for i, ref in enumerate(order):
            if progress:
                progress(i, len(order), ref)
            spec = specs[ref]
            now = datetime.now(UTC).replace(tzinfo=None)
            impl = _load_impl(spec, root)
            if impl is None:
                results[ref] = CheckResult(
                    ref,
                    CheckStatus.NOT_STARTED,
                    None,
                    None,
                    {},
                    now,
                    0.0,
                    f"no implementation at {spec.impl_file}",
                )
                continue
            need = required_reports(spec, impl, d)
            lacking = [s for s in need if received.isdisjoint(s.split("|"))]
            if lacking:
                results[ref] = CheckResult(
                    ref,
                    CheckStatus.NOT_RUN,
                    None,
                    None,
                    {},
                    now,
                    0.0,
                    "not received: " + ", ".join(s.replace("|", " or ") for s in lacking),
                )
                continue
            short = lacking_columns(spec, impl, need, d, got_cols)
            short = short or empty_columns(con, impl)
            if short:
                results[ref] = CheckResult(
                    ref,
                    CheckStatus.NOT_RUN,
                    None,
                    None,
                    {},
                    now,
                    0.0,
                    "column not in the files, or empty: " + ", ".join(short),
                )
                continue
            if impl.months > 1:
                n = con.execute("SELECT count(*) FROM v_months").fetchall()[0][0]
                if n < impl.months:
                    results[ref] = CheckResult(
                        ref,
                        CheckStatus.NOT_RUN,
                        None,
                        None,
                        {},
                        now,
                        0.0,
                        f"needs the Portfolio file of {impl.months} months; {n} loaded",
                    )
                    continue
            src = need[0] if need else None
            skipped = [s for s in impl.partial if s not in received]
            results[ref] = _run_in_memory(ctx, spec, impl, run_id, src, (params or {}).get(ref))
            if skipped and results[ref].status is not CheckStatus.FAILED:
                r = results[ref]
                part = "Run in part. The part that reads these reports was skipped: " + ", ".join(
                    d.report(s).name for s in skipped
                )
                r.message = f"{part}. {r.message}" if r.message else part
            gaps = missing_columns(spec, d, got_cols)
            if gaps:
                # Run on what was received; say which columns were blank, so the team knows
                # the result may be incomplete.
                note = "Columns not received (treated as blank): " + "; ".join(gaps)
                r = results[ref]
                r.message = f"{r.message}. {note}" if r.message else note
            if results[ref].exception_count:
                _share_exceptions(con, results)
        out = None
        if write:
            out = _write(e, run_id, results, _run_manifest(e, run_id, ctx, sheets, refs))
    finally:
        con.close()
    return RunSummary(run_id, results, out)
