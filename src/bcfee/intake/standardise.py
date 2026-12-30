"""Bronze -> Silver: rename to standard names, cast to standard type, tokenise PII, route rejects.

A Bronze row goes to Silver only when every mapped value either is missing or parses as
its standard type, and every Key column is present and is not a footer such as "Grand Total".
Otherwise the whole raw row goes to the rejects file with a ``_reasons`` list. So for every load::

    rows_bronze = rows_silver + rows_rejected

Duplicate keys are **not** rejected: DCI-03 must be able to see them. They are counted in
the manifest (``duplicate_keys``) and left in Silver.

PII columns (:data:`bcfee.dictionary.PII_COLUMNS`) are normalised, then replaced by
``T`` + the first 20 hex characters of HMAC-SHstandard6 with the engagement key. The same value
gives the same token in every report, so matching and network checks work on tokens.
Normalisation before hashing: mobile numbers keep their last 10 digits, emails are lower
case, birth dates are parsed as dates first, everything else is upper case with single
spaces.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import duckdb

from bcfee.dictionary import ReportSpec
from bcfee.intake.progress import LoadProgress
from bcfee.schemas.lineage import LINEAGE_COLUMNS
from bcfee.storage.manifest import ColumnMapping
from bcfee.storage.parquet import write_query
from bcfee.types import DataType, cast_sql, clean_sql, detect_date_format, quote_ident, sql_str

DATE_SAMPLE_SIZE = 5000
#: Footer rows that client systems append ("Grand Total", "Sub Total", "Total:") are
#: rejected when a Key column holds one of these words.
TOTAL_ROW_PATTERN = r"^(GRAND |SUB ?)?TOTALS?\b"
TOKEN_HEX_CHARS = 20


@dataclass
class StandardiseResult:
    rows_silver: int
    rows_rejected: int
    duplicate_keys: int
    control_totals: dict[str, Decimal]
    date_formats: dict[str, str | None]
    warnings: list[str] = field(default_factory=list)
    rejects_written: bool = False
    blank_columns: list[str] = field(default_factory=list)


def make_token(key: bytes, value: str) -> str:
    """The token for one already-normalised PII value."""
    return "T" + hmac.new(key, value.encode("utf-8"), hashlib.sha256).hexdigest()[:TOKEN_HEX_CHARS]


def register_tokeniser(con: duckdb.DuckDBPyConnection, key: bytes) -> None:
    """Define ``bcfee_token(v)``: :func:`make_token` computed inside DuckDB.

    HMAC-SHA256 is written out with DuckDB's native ``sha256`` (RFC 2104: the key padded to
    the 64-byte block, XORed with the inner and outer pads), so tokenising runs on every
    core in native code instead of calling Python once per batch; tokens are identical.
    """
    k = hashlib.sha256(key).digest() if len(key) > 64 else key
    k = k.ljust(64, b"\0")
    ipad = bytes(b ^ 0x36 for b in k).hex()
    opad = bytes(b ^ 0x5C for b in k).hex()
    inner = f"unhex(sha256(unhex('{ipad}') || encode(v)))"
    con.execute(
        "CREATE OR REPLACE TEMP MACRO bcfee_token(v) AS "
        f"CASE WHEN v IS NOT NULL THEN 'T' || left(sha256(unhex('{opad}') || {inner}), "
        f"{TOKEN_HEX_CHARS}) END"
    )


def _pii_normalised(raw: str, name: str, data_type: DataType, date_format: str | None) -> str:
    v = clean_sql(raw)
    if data_type is DataType.DATE:
        return f"CAST({cast_sql(raw, data_type, name, date_format)} AS VARCHAR)"
    if name == "mobile_no":
        digits = f"regexp_replace({v}, '[^0-9]', '', 'g')"
        return f"NULLIF(right({digits}, 10), '')"
    if name == "email":
        return f"lower({v})"
    return f"upper(regexp_replace(nfc_normalize({v}), '\\s+', ' ', 'g'))"


def standardise(
    con: duckdb.DuckDBPyConnection,
    report: ReportSpec,
    bronze_path: Path,
    mappings: list[ColumnMapping],
    silver_path: Path,
    rejects_path: Path,
    pii_key: bytes | None = None,
    progress: LoadProgress | None = None,
) -> StandardiseResult:
    from bcfee.intake.mapping import loaded_columns

    progress = progress or LoadProgress()
    cols = loaded_columns(mappings)
    # Without the engagement's key names cannot be tokenised: they are left blank, never
    # written in clear, and the rest of the file is still analysed.
    no_key = [] if pii_key else [n for n in cols if report.column(n).pii]
    cols = {n: h for n, h in cols.items() if n not in no_key}
    if pii_key:
        register_tokeniser(con, pii_key)

    con.execute(
        "CREATE OR REPLACE TEMP VIEW _bronze AS SELECT * FROM "
        f"read_parquet({sql_str(str(bronze_path))}, hive_partitioning=false)"
    )

    date_formats: dict[str, str | None] = {}
    value_exprs: list[str] = []
    present_exprs: list[str] = []
    std_names: list[str] = []
    for i, c in enumerate(report.columns):
        if c.name not in cols:
            continue
        src = quote_ident(cols[c.name])
        fmt = None
        if c.data_type is DataType.DATE:
            sample = [
                r[0]
                for r in con.execute(
                    f"SELECT DISTINCT {src} FROM _bronze WHERE {src} IS NOT NULL "
                    f"LIMIT {DATE_SAMPLE_SIZE}"
                ).fetchall()
            ]
            fmt = detect_date_format(
                con,
                sample,
                timestamp=c.physical_type == "TIMESTAMP" or c.name.endswith("_timestamp"),
            )
            date_formats[c.name] = fmt
        if c.pii:
            expr = f"bcfee_token({_pii_normalised(src, c.name, c.data_type, fmt)})"
        else:
            expr = cast_sql(src, c.data_type, c.name, fmt)
        value_exprs.append(f"{expr} AS __v{i}")
        present_exprs.append(f"({clean_sql(src)} IS NOT NULL) AS __p{i}")
        std_names.append(c.name)

    idx = {c.name: i for i, c in enumerate(report.columns)}
    reasons: list[str] = []
    for name in std_names:
        i, c = idx[name], report.column(name)
        if c.additional:  # left blank and counted (see _finish), the loan is kept
            continue
        reasons.append(
            f"CASE WHEN __p{i} AND __v{i} IS NULL THEN "
            f"{sql_str(f'{name}: not a valid {c.data_type.value}')} END"
        )
    for k in report.key_columns:
        if k in cols:
            value_exprs.append(f"upper({clean_sql(quote_ident(cols[k]))}) AS __k{idx[k]}")
            reasons.append(
                f"CASE WHEN NOT __p{idx[k]} THEN {sql_str(f'{k}: key is blank')} "
                f"WHEN regexp_matches(__k{idx[k]}, {sql_str(TOTAL_ROW_PATTERN)}) "
                f"THEN {sql_str(f'{k}: looks like a total row')} END"
            )
    reasons_sql = (
        f"[x FOR x IN [{', '.join(reasons)}]::VARCHAR[] IF x IS NOT NULL]"
        if reasons
        else "[]::VARCHAR[]"
    )

    # Every cell is typed once, on its way into the Silver file. Rejected rows, usually none,
    # are read again for their file.
    lineage = ", ".join(quote_ident(n) for n in LINEAGE_COLUMNS)
    typed = ", ".join([*value_exprs, *present_exprs])
    con.execute(
        f"CREATE OR REPLACE TEMP VIEW _judged AS SELECT *, {reasons_sql} AS _reasons FROM "
        f"(SELECT {typed + ', ' if typed else ''}{lineage} FROM _bronze)"
    )
    try:
        res = _finish(con, report, cols, date_formats, silver_path, rejects_path, progress)
        if no_key:
            res.blank_columns = no_key
            res.warnings.append(
                f"{', '.join(no_key)}: left blank, no PII key was entered (enter it and rebuild "
                "on Column mapping to fill it)"
            )
        return res
    finally:
        con.execute("DROP VIEW IF EXISTS _judged")
        con.execute("DROP VIEW IF EXISTS _bronze")


def _finish(
    con: duckdb.DuckDBPyConnection,
    report: ReportSpec,
    cols: dict[str, str],
    date_formats: dict[str, str | None],
    silver_path: Path,
    rejects_path: Path,
    progress: LoadProgress,
) -> StandardiseResult:

    silver_cols = []
    for i, c in enumerate(report.columns):
        if c.name in cols:
            silver_cols.append(f"CAST(__v{i} AS {c.physical_type}) AS {quote_ident(c.name)}")
        else:
            silver_cols.append(f"CAST(NULL AS {c.physical_type}) AS {quote_ident(c.name)}")
    lineage = ", ".join(quote_ident(n) for n in LINEAGE_COLUMNS)
    silver_q = f"SELECT {', '.join(silver_cols)}, {lineage} FROM _judged WHERE len(_reasons) = 0"
    progress.stage("type")
    # Pushed into the scan, the filter would type the cells it looks at a second time.
    con.execute("SET disabled_optimizers = 'filter_pushdown'").fetchall()
    try:
        with progress.watch(con):
            rows_silver = write_query(con, silver_q, silver_path)
    finally:
        con.execute("SET disabled_optimizers = ''").fetchall()
    progress.stage("total")

    raw_cols = [
        quote_ident(r[0])
        for r in con.execute("DESCRIBE _bronze").fetchall()
        if r[0] not in LINEAGE_COLUMNS
    ]
    rows = con.execute("SELECT count(*) FROM _bronze").fetchall()[0][0]
    rows_rejected = rows - rows_silver
    rejects_written = False
    if rows_rejected:
        raw = ", ".join(f"b.{c}" for c in [*raw_cols, *(quote_ident(n) for n in LINEAGE_COLUMNS)])
        rej_q = (
            f"SELECT {raw}, j._reasons FROM _bronze b JOIN "
            "(SELECT _row_no, _reasons FROM _judged WHERE len(_reasons) > 0) j USING (_row_no)"
        )
        write_query(con, rej_q, rejects_path)
        rejects_written = True

    silver = f"read_parquet({sql_str(str(silver_path))}, hive_partitioning=false)"
    dup = 0
    keys = report.key_columns
    if keys and all(k in cols for k in keys):
        kl = ", ".join(quote_ident(k) for k in keys)
        dup = con.execute(
            f"SELECT coalesce(sum(n), 0) FROM (SELECT count(*) AS n FROM {silver} "
            f"GROUP BY {kl} HAVING count(*) > 1)"
        ).fetchall()[0][0]

    totals: dict[str, Decimal] = {}
    amount_cols = [
        c.name
        for c in report.columns
        if c.name in cols and c.data_type is DataType.AMOUNT and not c.pii
    ]
    if amount_cols:
        row = con.execute(
            "SELECT "
            + ", ".join(f"coalesce(sum({quote_ident(a)}), 0)" for a in amount_cols)
            + f" FROM {silver}"
        ).fetchall()[0]
        totals = {a: Decimal(str(v)) for a, v in zip(amount_cols, row, strict=True)}

    warnings: list[str] = []
    for c in report.columns:
        if c.name in cols and c.data_type is DataType.RATE:
            n, small = con.execute(
                f"SELECT count({quote_ident(c.name)}), "
                f"count(*) FILTER (WHERE {quote_ident(c.name)} > 0 AND {quote_ident(c.name)} < 1)"
                f" FROM {silver}"
            ).fetchall()[0]
            if n and small / n > 0.5:
                warnings.append(
                    f"{c.name}: {small} of {n} values are under 1; rates should be percent "
                    "(12.5 = 12.5%), these look like fractions"
                )
    # A cell with something in it whose column is blank in Silver was not a valid value.
    extra = [
        c
        for c in report.columns
        if c.additional and c.name in cols and c.data_type not in (DataType.TEXT, DataType.CODE)
    ]
    if extra:

        def filled(source: str) -> tuple:
            cells = ", ".join(f"count({clean_sql(quote_ident(cols[c.name]))})" for c in extra)
            return con.execute(f"SELECT {cells} FROM {source}").fetchall()[0]

        had = filled("_bronze")
        out = (0,) * len(extra)
        if rejects_written:
            out = filled(f"read_parquet({sql_str(str(rejects_path))}, hive_partitioning=false)")
        kept = con.execute(
            f"SELECT {', '.join(f'count({quote_ident(c.name)})' for c in extra)} FROM {silver}"
        ).fetchall()[0]
        bad = [h - o - k for h, o, k in zip(had, out, kept, strict=True)]
        for c, n in zip(extra, bad, strict=True):
            if n:
                warnings.append(
                    f"{c.name}: {n:,} value(s) are not a valid {c.data_type.value} and were "
                    "left blank (the rows are kept)"
                )
    for name, fmt in date_formats.items():
        if fmt is None and not report.column(name).additional:  # those are counted above
            warnings.append(f"{name}: no date format parsed the sample")

    return StandardiseResult(
        rows_silver=rows_silver,
        rows_rejected=rows_rejected,
        duplicate_keys=int(dup),
        control_totals=totals,
        date_formats=date_formats,
        warnings=warnings,
        rejects_written=rejects_written,
    )
