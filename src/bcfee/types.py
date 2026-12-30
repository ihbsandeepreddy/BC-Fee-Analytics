"""business data types, their physical types, and the SQL that casts raw text to them.

Every column in the standard column dictionary has one of seven business types. Each
business type maps to exactly one physical type (with two documented name-based
exceptions), so a standard column is typed the same way in every report:

=========  ==========================  =====================================================
standard type   DuckDB type                 Parsing rules applied by :func:`cast_sql`
=========  ==========================  =====================================================
Amount     DECIMAL(18,2)               Strip spaces, commas, ``Rs``/``INR``/``₹`` prefixes and
                                       ``Dr`` suffixes. ``(1,000)`` and ``1,000 Cr`` mean -1000.
                                       Never float.
Text       VARCHAR                     Trimmed, Unicode NFC.
Date       DATE                        Per-column format detected at intake (see
                                       :func:`detect_date_format`); ISO dates and Excel serials
                                       always accepted; years outside 1900-2100 rejected.
           TIMESTAMP                   For ``*_timestamp`` columns.
Code       VARCHAR                     Upper-cased, trimmed, inner whitespace collapsed.
Rate       DECIMAL(9,4)                Percent per annum: 12.5 means 12.5%. ``%`` stripped.
Integer    INTEGER                     Commas stripped; ``12.0`` accepted; ``12.5`` rejected.
           BIGINT                      For ``*_count`` columns.
Flag       BOOLEAN                     Y/N, Yes/No, 1/0, True/False, T/F.
=========  ==========================  =====================================================

Values in :data:`NULL_TOKENS` (blank, ``-``, ``NA``, ``N/A``, ``NULL`` ...) are treated as
missing for every type. A value that is present but cannot be cast makes the row a reject.
"""

from __future__ import annotations

import re
from enum import StrEnum


class DataType(StrEnum):
    """The seven business types used in the standard column names."""

    AMOUNT = "Amount"
    TEXT = "Text"
    DATE = "Date"
    CODE = "Code"
    RATE = "Rate"
    INTEGER = "Integer"
    FLAG = "Flag"


#: Raw values that mean "no value" in client exports, compared after trim + upper.
NULL_TOKENS: tuple[str, ...] = ("", "-", "--", "NA", "N/A", "N.A.", "NULL", "NONE", "NIL", "#N/A")

_NULL_TOKEN_RE = "'" + "|".join(re.escape(t) for t in NULL_TOKENS) + "'"  # no quotes inside

DATE_MIN_YEAR = 1900
DATE_MAX_YEAR = 2100

#: Candidate date formats, in tie-break order. Day-first formats come before month-first
#: ones because Indian client systems export day-first; ``%m/%d/%Y`` only wins when it parses
#: strictly more values than every day-first format.
DATE_FORMATS: tuple[str, ...] = (
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%d-%b-%Y",
    "%d-%b-%y",
    "%d/%b/%Y",
    "%d %b %Y",
    "%d-%B-%Y",
    "%d %B %Y",
    "%d-%m-%y",
    "%d/%m/%y",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y%m%d",
    "%m/%d/%Y",
)

_TIME_SUFFIXES: tuple[str, ...] = (" %H:%M:%S", " %H:%M", " %I:%M:%S %p", " %I:%M %p")

#: Candidate timestamp formats: each date format with each time suffix, plus ISO with a T.
TIMESTAMP_FORMATS: tuple[str, ...] = tuple(
    [d + t for d in DATE_FORMATS for t in _TIME_SUFFIXES]
    + ["%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S.%f"]
)

#: Marker returned by :func:`detect_date_format` when a column holds Excel serial numbers.
EXCEL_SERIAL = "excel_serial"

_EXCEL_EPOCH = "DATE '1899-12-30'"
_ISO_FALLBACKS = ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S")


def physical_type(data_type: DataType | str, column_name: str) -> str:
    """Return the DuckDB type a standard column is stored as in Silver and later layers."""
    dt = DataType(data_type)
    if dt is DataType.AMOUNT:
        return "DECIMAL(18,2)"
    if dt is DataType.RATE:
        return "DECIMAL(9,4)"
    if dt is DataType.DATE:
        return "TIMESTAMP" if column_name.endswith("_timestamp") else "DATE"
    if dt is DataType.INTEGER:
        return "BIGINT" if column_name.endswith("_count") else "INTEGER"
    if dt is DataType.FLAG:
        return "BOOLEAN"
    return "VARCHAR"


def quote_ident(name: str) -> str:
    """Quote an identifier for DuckDB SQL."""
    return '"' + name.replace('"', '""') + '"'


def sql_str(value: str) -> str:
    """Quote a string literal for DuckDB SQL."""
    return "'" + value.replace("'", "''") + "'"


def clean_sql(raw: str) -> str:
    """SQL for the trimmed raw value, NULL when it is blank or a null token."""
    # One anchored regex instead of an IN list: same test, about 3x cheaper for DuckDB to
    # plan, which matters because typing expressions repeat this many times per column.
    return (
        f"(CASE WHEN regexp_full_match(upper(trim({raw})), {_NULL_TOKEN_RE}) THEN NULL "
        f"ELSE trim({raw}) END)"
    )


def sibling_formats(fmt: str) -> list[str]:
    """``fmt`` plus the same field order with other separators: ``%d-%m-%Y`` also accepts
    ``%d/%m/%Y`` and ``%d.%m.%Y``. Field order never changes, so this adds no ambiguity."""
    out = [fmt]
    m = re.search(r"[ T]%[HI]", fmt)
    date_part, time_part = (fmt[: m.start()], fmt[m.start() :]) if m else (fmt, "")
    for sep in ("-", "/", ".", " "):
        for old in ("-", "/", ".", " "):
            if old in date_part and old != sep:
                alt = date_part.replace(old, sep) + time_part
                if alt not in out:
                    out.append(alt)
    return out


def _date_sql(v: str, fmt: str | None, timestamp: bool) -> str:
    parts: list[str] = []
    target = "TIMESTAMP" if timestamp else "DATE"
    fmts = sibling_formats(fmt) if fmt and fmt != EXCEL_SERIAL else []
    fmts += [iso for iso in _ISO_FALLBACKS if iso not in fmts]
    # One try_strptime over the list (first format that parses wins) is about 8x faster
    # than a COALESCE of one call per format, where every failed call is costly.
    parts.append(f"CAST(try_strptime({v}, [{', '.join(sql_str(f) for f in fmts)}]) AS {target})")
    serial = (
        f"CASE WHEN regexp_full_match({v}, '[0-9]{{4,5}}(\\.[0-9]+)?') THEN "
        f"CAST({_EXCEL_EPOCH} + CAST(floor(CAST({v} AS DOUBLE)) AS INTEGER) AS {target}) END"
    )
    parts.append(serial)
    parsed = "COALESCE(" + ", ".join(parts) + ")"
    return (
        f"(CASE WHEN year({parsed}) BETWEEN {DATE_MIN_YEAR} AND {DATE_MAX_YEAR} THEN {parsed} END)"
    )


def cast_sql(
    raw: str,
    data_type: DataType | str,
    column_name: str,
    date_format: str | None = None,
) -> str:
    """SQL expression casting the VARCHAR expression ``raw`` to the column's physical type.

    The expression yields NULL both for missing values and for values that fail to parse;
    callers tell the two apart by testing :func:`clean_sql` for NULL (see
    :mod:`bcfee.intake.standardise`).
    """
    dt = DataType(data_type)
    v = clean_sql(raw)
    phys = physical_type(dt, column_name)

    if dt is DataType.TEXT:
        # Control characters from system exports become spaces.
        return f"nfc_normalize(regexp_replace({v}, '[\\x00-\\x1F\\x7F]+', ' ', 'g'))"
    if dt is DataType.CODE:
        # A code saved by Excel as a number comes back as '12345.0': drop the '.0'.
        u = f"upper(regexp_replace({v}, '\\s+', ' ', 'g'))"
        return f"regexp_replace({u}, '^([0-9]+)\\.0+$', '\\1')"
    if dt is DataType.FLAG:
        u = f"upper({v})"
        return (
            f"(CASE WHEN {u} IN ('Y','YES','1','1.0','TRUE','T','ON') THEN TRUE "
            f"WHEN {u} IN ('N','NO','0','0.0','FALSE','F','OFF') THEN FALSE END)"
        )
    if dt is DataType.AMOUNT:
        s0 = f"upper(regexp_replace({v}, '\\s+', '', 'g'))"
        s1 = f"regexp_replace({s0}, '(CR|DR)\\.?$', '')"  # credit/debit marker
        s2 = f"regexp_replace({s1}, '^\\((.*)\\)$', '\\1')"  # accounting brackets
        s3 = f"regexp_replace({s2}, '^(RS\\.?|INR|₹)', '')"
        s4 = f"regexp_replace({s3}, '/-$', '')"  # '1,000/-'
        # A trailing minus ('1,234.00-', some core-banking exports) is a negative.
        num = f"regexp_replace(replace({s4}, ',', ''), '^([0-9.]+)-$', '-\\1')"
        val = (
            f"COALESCE(TRY_CAST({num} AS DECIMAL(18,2)), "
            f"TRY_CAST(TRY_CAST({num} AS DOUBLE) AS DECIMAL(18,2)))"
        )
        # A Cr suffix or brackets mark a credit: always negative, never double-negated.
        credit = f"(regexp_matches({s0}, 'CR\\.?$') OR {s1} LIKE '(%)')"
        # Most cells are plain numbers: only the others go through the text clean-up.
        plain = f"TRY_CAST({raw} AS DECIMAL(18,2))"
        return f"COALESCE({plain}, CASE WHEN {credit} THEN -abs({val}) ELSE {val} END)"
    if dt is DataType.RATE:
        num = f"replace(replace(regexp_replace({v}, '\\s+', '', 'g'), '%', ''), ',', '')"
        return f"TRY_CAST({num} AS DECIMAL(9,4))"
    if dt is DataType.INTEGER:
        num = f"replace(regexp_replace({v}, '\\s+', '', 'g'), ',', '')"
        whole = f"regexp_replace({num}, '\\.0*$', '')"
        return (
            f"(CASE WHEN regexp_full_match({raw}, '[0-9]{{1,9}}') THEN CAST({raw} AS {phys}) "
            f"WHEN regexp_full_match({num}, '[+-]?[0-9]+(\\.0*)?') "
            f"THEN TRY_CAST({whole} AS {phys}) END)"
        )
    if dt is DataType.DATE:
        return _date_sql(v, date_format, timestamp=phys == "TIMESTAMP")
    raise ValueError(f"unhandled data type {dt}")  # pragma: no cover


_DATE_PROBE = 64


def _date_counts(con, formats: tuple[str, ...], sample: list[str]) -> list[int]:
    """Values of ``sample`` each format parses (year in range), then Excel-serial-looking."""
    selects = ", ".join(
        f"count(*) FILTER (WHERE year(try_strptime(v, {sql_str(f)})) "
        f"BETWEEN {DATE_MIN_YEAR} AND {DATE_MAX_YEAR}) AS c{i}"
        for i, f in enumerate(formats)
    )
    serial = "count(*) FILTER (WHERE regexp_full_match(v, '[0-9]{4,5}(\\.[0-9]+)?')) AS cs"
    return list(
        con.execute(
            f"SELECT {selects}, {serial} FROM (SELECT unnest(?::VARCHAR[]) AS v)", [sample]
        ).fetchall()[0]
    )


def detect_date_format(con, values: list[str], timestamp: bool = False) -> str | None:
    """Pick the format that parses the most of ``values`` (a sample of raw strings).

    Returns one of :data:`DATE_FORMATS` / :data:`TIMESTAMP_FORMATS`, :data:`EXCEL_SERIAL`,
    or ``None`` when the sample is empty or nothing parses. Only years in range count, so
    ``01-Jul-26`` picks ``%d-%b-%y`` rather than ``%d-%b-%Y`` (which reads year 26). Ties go
    to the earlier format, so day-first wins over month-first when both parse everything.
    """
    sample = [v.strip() for v in values if v is not None and v.strip().upper() not in NULL_TOKENS]
    if not sample:
        return None
    # A date column may still carry a time of day (journal entry stamps): date formats are
    # tried first, then timestamp formats, whose result is cast to a date.
    formats = TIMESTAMP_FORMATS + DATE_FORMATS if timestamp else DATE_FORMATS + TIMESTAMP_FORMATS
    # Every failed parse is costly and most of ~80 formats fail on most values, so the
    # formats are first tried on a few values; only those that parse any of them are then
    # counted over the whole sample (all of them if none parsed, so nothing is missed).
    if len(sample) > _DATE_PROBE:
        probe = _date_counts(con, formats, sample[:_DATE_PROBE])[:-1]
        kept = [f for f, n in zip(formats, probe, strict=True) if n]
        formats = tuple(kept) if kept else formats
    row = _date_counts(con, formats, sample)
    counts = list(row[:-1])
    best = max(counts)
    if row[-1] > best:
        return EXCEL_SERIAL
    if best == 0:
        return None
    return formats[counts.index(best)]
