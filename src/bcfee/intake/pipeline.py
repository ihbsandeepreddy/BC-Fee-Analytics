"""Intake entry points: land a client file, write Bronze, standardise to Silver.

:func:`ingest_file` is the single call the CLI, UI and tests use. It is idempotent: loading
the same bytes again for the same report and date returns the existing load unless
``force=True``; under another date it is refused, as its rows would count twice. Loading a
different file for the same report and date supersedes the earlier load (its files stay
on disk until the auditor frees the space; the manifest and catalog stop reading them).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb
import pyarrow as pa

from bcfee import limits
from bcfee.dictionary import Dictionary, ReportSpec, load_dictionary
from bcfee.intake.detect import detect_report
from bcfee.intake.mapping import (
    loaded_columns,
    map_headers,
    read_confirmed,
    write_mapping_file,
)
from bcfee.intake.progress import REBUILD, LoadProgress
from bcfee.intake.readers import read_file, sample_column
from bcfee.intake.standardise import standardise
from bcfee.schemas.lineage import LINEAGE_COLUMNS
from bcfee.storage import files
from bcfee.storage.catalog import refresh_catalog
from bcfee.storage.engagement import Engagement
from bcfee.storage.manifest import LoadRecord, Manifest
from bcfee.storage.parquet import write_query
from bcfee.types import DataType, cast_sql, detect_date_format, quote_ident, sql_str

#: DuckDB working memory for one load (override with ``BCFEE_MEMORY_LIMIT=4GB``). Beyond
#: it work spills to the engagement's ``.tmp`` folder. Measured on 2 crore rows: 2 GB keeps
#: memory flat (1.9 GB peak, against 3.9 GB uncapped) for 8% more time; 1 GB is much slower.


def _connect(e: Engagement) -> duckdb.DuckDBPyConnection:
    """A working connection whose overflow (very large files) spills to the engagement's
    ``.tmp`` folder, not to the folder the app was started from."""
    tmp = e.root / ".tmp"
    tmp.mkdir(exist_ok=True)
    return duckdb.connect(config={**limits.config(), "temp_directory": str(tmp)})


def sha256_file(path: Path, progress: LoadProgress | None = None) -> str:
    h = hashlib.sha256()
    size, done = max(path.stat().st_size, 1), 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
            done += len(chunk)
            if progress:
                progress.at(done / size)
    return h.hexdigest()


def pii_key_from_env() -> bytes | None:
    """The engagement PII key from ``BCFEE_PII_KEY`` (hex, or any text), if set."""
    raw = os.environ.get("BCFEE_PII_KEY")
    if not raw:
        return None
    try:
        return bytes.fromhex(raw)
    except ValueError:
        return raw.encode("utf-8")


def _copy(src: Path, dest: Path, progress: LoadProgress) -> None:
    """Copy ``src`` under a temporary name, then rename: a load stopped part-way never
    leaves a cut-off file that looks like the original."""
    tmp = dest.with_name(dest.name + ".tmp")
    size, done = max(src.stat().st_size, 1), 0
    try:
        with src.open("rb") as i, tmp.open("wb") as o:
            while chunk := i.read(16 << 20):
                o.write(chunk)
                done += len(chunk)
                progress.at(done / size)
        shutil.copystat(src, tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _land(
    e: Engagement, src: Path, report: str, as_on_date: date, sha: str, progress: LoadProgress
) -> Path:
    dest = e.partition_dir("landing", report, as_on_date) / f"{sha[:12]}_{src.name}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        _copy(src, dest, progress)
        dest.chmod(stat.S_IRUSR | stat.S_IRGRP)
    return dest


#: Keys the as-on date of the load stands in for when the file does not carry them.
PERIOD_KEYS = frozenset({"report_month"})


def _missing_required(report: ReportSpec, loaded: dict[str, str]) -> list[str]:
    return [c for c in report.required_columns if c not in loaded]


def _run_silver(
    con: duckdb.DuckDBPyConnection,
    e: Engagement,
    report: ReportSpec,
    rec: LoadRecord,
    pii_key: bytes | None,
    progress: LoadProgress | None = None,
) -> LoadRecord:
    """Standardise one load's Bronze file into a new Silver version."""
    loaded = loaded_columns(rec.mapping)
    rec.missing_required = _missing_required(report, loaded)
    missing_keys = [k for k in report.key_columns if k not in loaded]
    # A key some heading may be waits for the auditor to say so. One that no heading is like
    # (or the period, which the as-on date gives) does not hold up the rest of the file.
    offered = {m.standard for m in rec.mapping if m.method in ("fuzzy", "conflict")}
    if offered & (set(missing_keys) - PERIOD_KEYS) or len(loaded) < 2:
        rec.status = "needs_mapping"
        rec.warnings = [f"key column(s) not mapped: {', '.join(missing_keys)}"]
        return rec
    version = rec.silver_version + 1
    suffix = "" if version == 1 else f".v{version}"
    silver = (
        e.partition_dir("silver", report.slug, rec.as_on_date)
        / f"part-{rec.load_id}{suffix}.parquet"
    )
    rejects = e.rejects_dir(report.slug, rec.as_on_date) / f"part-{rec.load_id}{suffix}.parquet"
    res = standardise(
        con, report, e.absolute(rec.bronze_path), rec.mapping, silver, rejects, pii_key, progress
    )
    rec.silver_version = version
    rec.silver_path = e.relative(silver)
    rec.rejects_path = e.relative(rejects) if res.rejects_written else None
    rec.rows_silver = res.rows_silver
    rec.rows_rejected = res.rows_rejected
    rec.duplicate_keys = res.duplicate_keys
    rec.control_totals = res.control_totals
    rec.date_formats = res.date_formats
    pending = [m.source for m in rec.mapping if m.method in ("fuzzy", "conflict")]
    rec.warnings = list(res.warnings)
    if pending:
        rec.warnings.append(f"headers awaiting confirmation: {', '.join(pending)}")
    rec.blank_columns = res.blank_columns + missing_keys
    rec.months = files.month_rows(e, rec.silver_path) if report.slug in files.SNAPSHOTS else {}
    if missing_keys:
        rec.warnings.append(
            f"key column(s) not mapped: {', '.join(missing_keys)}. The tests that need them "
            "are not run"
        )
    if rec.missing_required:
        rec.warnings.append(f"required columns not found: {', '.join(rec.missing_required)}")
    rec.status = "silver"
    return rec


class LoadRefused(ValueError):
    """A file not loaded because its rows would count twice or replace another month."""


def _check_month(src: Path, raw, column: str | None, as_on_date: date) -> None:
    """Stop before a long load when every row looked at (the start, middle and end of the
    file) is of one month and it is not the as-on date's: the date is a slip, and the file
    would replace that other month's."""
    if column is None:
        return
    values = sample_column(src, raw, column)
    con = duckdb.connect()
    try:
        fmt = detect_date_format(con, values)
        found = con.execute(
            f"SELECT DISTINCT last_day({cast_sql('v', DataType.DATE, 'report_month', fmt)}) "
            "FROM (SELECT unnest(?::VARCHAR[]) AS v)",
            [values],
        ).fetchall()
    finally:
        con.close()
    seen = {m for (m,) in found if m}
    if len(seen) == 1 and (m := seen.pop()).replace(day=1) != as_on_date.replace(day=1):
        raise LoadRefused(
            f"The rows of this file are for {m:%B %Y}, but the as-on date entered is "
            f"{as_on_date:%d-%m-%Y}. It was not loaded. Enter {m:%d-%m-%Y} and load it again."
        )


def ingest_file(
    e: Engagement,
    path: str | Path,
    as_on_date: date,
    report: str | None = None,
    sheet: str | None = None,
    header_row: int | None = None,
    pii_key: bytes | None = None,
    force: bool = False,
    dictionary: Dictionary | None = None,
    refresh: bool = True,
    on_progress: Callable[[float, str], None] | None = None,
) -> LoadRecord:
    """Land, Bronze and Silver one client file. Returns its manifest record.
    ``on_progress(fraction, stage)`` is called as the load moves on.

    ``refresh=False`` leaves the catalog views alone: a caller loading many files refreshes
    once at the end (:func:`bcfee.storage.catalog.refresh_catalog`)."""
    d = dictionary or load_dictionary()
    src = Path(path)
    progress = LoadProgress(on_progress)
    progress.stage("hash")
    sha = sha256_file(src, progress)
    progress.stage("count")
    known = set(d.alias_index)
    raw = read_file(src, known, sheet=sheet, header_row=header_row, stream=True, progress=progress)
    det = detect_report(d, src.name, raw.headers, explicit=report)
    spec = d.report(det.report)

    manifest = Manifest.read(e)
    existing = manifest.find_hash(spec.slug, as_on_date, sha)
    if existing and not force:
        if not existing.included:  # left out of the runs earlier: loading it is to use it
            existing.included = True
            manifest.write(e)
        return existing
    twin = manifest.find_same_file(spec.slug, sha)
    if twin and twin.as_on_date != as_on_date and not force:
        raise LoadRefused(
            f"This same file is already loaded as on {twin.as_on_date:%d-%m-%Y}. Loading it "
            f"again as on {as_on_date:%d-%m-%Y} would count its rows twice, so it was not "
            'loaded. To correct the date, tick "Reload even if this exact file was loaded '
            'before": it then moves to the new date.'
        )

    mapping = map_headers(
        d, spec, raw.headers, read_confirmed(e.mapping_path(spec.slug), as_on_date)
    )

    if spec.slug in files.SNAPSHOTS and not force:
        _check_month(src, raw, loaded_columns(mapping).get("report_month"), as_on_date)

    loaded_at = datetime.now(UTC).replace(tzinfo=None)
    load_id = f"{loaded_at:%Y%m%dT%H%M%S%f}-{sha[:8]}"
    progress.stage("land")
    landing = _land(e, src, spec.slug, as_on_date, sha, progress)

    # Lineage is added as constants in SQL: no per-row Python objects, so the file can
    # stream from disk to Bronze with bounded memory.
    lineage = {
        "_load_id": f"CAST({sql_str(load_id)} AS VARCHAR)",
        "_source_file": f"CAST({sql_str(src.name)} AS VARCHAR)",
        "_source_hash": f"CAST({sql_str(sha)} AS VARCHAR)",
        "_sheet": f"CAST({sql_str(raw.sheet)} AS VARCHAR)" if raw.sheet else "NULL::VARCHAR",
        "_row_no": "CAST(_row_no AS BIGINT)",
        "_tape_date": f"DATE {sql_str(as_on_date.isoformat())}",
        "_loaded_at": f"CAST({sql_str(loaded_at.isoformat(sep=' '))} AS TIMESTAMP)",
    }
    # Data columns in file order, then lineage in the documented order.
    select = ", ".join(
        [quote_ident(h) for h in raw.headers]
        + [f"{v} AS {quote_ident(k)}" for k, v in lineage.items()]
    )

    con = _connect(e)
    try:
        bronze = e.partition_dir("bronze", spec.slug, as_on_date) / f"part-{load_id}.parquet"
        con.register("_raw", raw.table)
        progress.stage("read")
        try:
            rows_bronze = write_query(con, f"SELECT {select} FROM _raw", bronze)
            exact = raw.verify is None or raw.verify()
        except (duckdb.Error, pa.ArrowException):
            if raw.verify is None:
                raise
            exact = False
        con.unregister("_raw")
        if not exact:
            # The fast reader could not number every row exactly: read it again the slow way.
            bronze.unlink(missing_ok=True)
            progress.stage("again")
            raw = read_file(
                src, known, sheet=sheet, header_row=header_row, stream=True, fast=False,
                progress=progress,
            )  # fmt: skip
            con.register("_raw", raw.table)
            rows_bronze = write_query(con, f"SELECT {select} FROM _raw", bronze)
            con.unregister("_raw")

        rec = LoadRecord(
            load_id=load_id,
            report=spec.slug,
            as_on_date=as_on_date,
            source_name=src.name,
            sha256=sha,
            size_bytes=src.stat().st_size,
            landing_path=e.relative(landing),
            bronze_path=e.relative(bronze),
            sheet=raw.sheet,
            header_row=raw.header_row,
            rows_bronze=rows_bronze,
            mapping=mapping,
            loaded_at=loaded_at,
        )
        rec = _run_silver(con, e, spec, rec, pii_key, progress)
        uneven = raw.uneven() if raw.uneven else 0
        if uneven:
            rec.warnings.append(
                f"{uneven:,} rows do not have the same number of values as the header "
                f"({len(raw.headers)}): check them, their values may sit in the wrong column"
            )
    finally:
        con.close()

    write_mapping_file(e.mapping_path(spec.slug), spec.slug, rec.mapping)
    manifest = Manifest.read(e)
    manifest.add(rec)
    if twin and twin.current:  # the same file under a corrected date
        manifest.get(twin.load_id).superseded_by = rec.load_id
    manifest.write(e)
    if refresh:
        refresh_catalog(e, d)
    return rec


def restandardise(
    e: Engagement,
    load_id: str,
    pii_key: bytes | None = None,
    dictionary: Dictionary | None = None,
    refresh: bool = True,
    on_progress: Callable[[float, str], None] | None = None,
) -> LoadRecord:
    """Re-map and re-type an existing load after the auditor edits ``mappings/<report>.yaml``.

    Bronze is not re-read from the client file; a new Silver version is written.
    """
    d = dictionary or load_dictionary()
    manifest = Manifest.read(e)
    rec = manifest.get(load_id).model_copy(deep=True)
    spec = d.report(rec.report)
    con = _connect(e)
    try:
        headers = [
            r[0]
            for r in con.execute(
                "DESCRIBE SELECT * FROM read_parquet(?, hive_partitioning=false)",
                [str(e.absolute(rec.bronze_path))],
            ).fetchall()
            if r[0] not in LINEAGE_COLUMNS
        ]
        before = loaded_columns(rec.mapping)
        rec.mapping = map_headers(
            d, spec, headers, read_confirmed(e.mapping_path(spec.slug), rec.as_on_date)
        )
        if loaded_columns(rec.mapping) != before:
            rec.columns_checked_at = None  # not what the auditor confirmed any more
        rec = _run_silver(con, e, spec, rec, pii_key, LoadProgress(on_progress, REBUILD))
    finally:
        con.close()
    write_mapping_file(e.mapping_path(spec.slug), spec.slug, rec.mapping)
    manifest.replace(rec)
    manifest.write(e)
    if refresh:
        refresh_catalog(e, d)
    return rec
