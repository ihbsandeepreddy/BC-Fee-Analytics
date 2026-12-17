"""The Results layer contract: every check writes exactly these two tables.

``results/run_id=<uuid>/exceptions.parquet`` holds one row per exception, and
``results/run_id=<uuid>/check_runs.parquet`` one summary row per check per run. The check
engine (M6), review (M8) and reporting (M9) modules depend only on these schemas.
"""

from __future__ import annotations

from enum import StrEnum

import pyarrow as pa


class Severity(StrEnum):
    HIGH = "High"
    MEDIUM = "Medium"
    LOW = "Low"


class CheckStatus(StrEnum):
    """Values for the A4A/A4B Status column, driven by run results."""

    NOT_STARTED = "Not started"
    NOT_RUN = "Not run, data not received"
    NO_EXCEPTIONS = "Run, no exceptions"
    EXCEPTIONS = "Run, exceptions to review"
    REVIEWED = "Reviewed"
    FAILED = "Run failed"


EXCEPTIONS_SCHEMA = pa.schema(
    [
        pa.field("run_id", pa.string(), nullable=False),  # UUID of the catalog run
        pa.field("check_ref", pa.string(), nullable=False),  # A4A/A4B code, e.g. ATC-01
        pa.field("entity_type", pa.string(), nullable=False),  # lan, customer, dealer, gl_code...
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("severity", pa.string(), nullable=False),  # Severity
        pa.field("amount_at_risk", pa.decimal128(18, 2)),
        pa.field("expected", pa.string()),
        pa.field("actual", pa.string()),
        pa.field("difference", pa.decimal128(18, 2)),
        pa.field("details", pa.string()),  # JSON object, check-specific fields
        pa.field("as_on_date", pa.date32()),
        pa.field("source_report", pa.string()),  # report slug the exception was found in
        pa.field("source_load_id", pa.string()),  # manifest load, for drill-down
        pa.field("source_row_no", pa.int64()),
        pa.field("status", pa.string()),  # auditor disposition; NULL = open
        pa.field("reviewer", pa.string()),
        pa.field("comment", pa.string()),
    ]
)

CHECK_RUNS_SCHEMA = pa.schema(
    [
        pa.field("run_id", pa.string(), nullable=False),
        pa.field("check_ref", pa.string(), nullable=False),
        pa.field("status", pa.string(), nullable=False),  # CheckStatus
        pa.field("population_count", pa.int64()),
        pa.field("exception_count", pa.int64()),
        pa.field("amount_at_risk", pa.decimal128(18, 2)),
        pa.field("parameters", pa.string()),  # JSON of parameter values used
        pa.field("started_at", pa.timestamp("us")),
        pa.field("runtime_seconds", pa.float64()),
        pa.field("code_version", pa.string()),
        pa.field("message", pa.string()),  # error or "data not received" detail
    ]
)


class Disposition(StrEnum):
    """An auditor's conclusion on one exception (the Exception Log status)."""

    OPEN = "Open"
    EXPLAINED = "Explained, no misstatement"
    MISSTATEMENT = "Misstatement"
    CONTROL = "Control deficiency"
    FOLLOW_UP = "Follow up with client"


#: ``review/dispositions/part-<stamp>.parquet``: append-only log of auditor decisions. The
#: latest row per ``(check_ref, entity_id)`` wins, so a decision carries over to later runs
#: that flag the same entity again.
DISPOSITIONS_SCHEMA = pa.schema(
    [
        pa.field("check_ref", pa.string(), nullable=False),
        pa.field("entity_id", pa.string(), nullable=False),
        pa.field("status", pa.string(), nullable=False),  # Disposition
        pa.field("reviewer", pa.string(), nullable=False),
        pa.field("comment", pa.string()),
        pa.field("run_id", pa.string()),  # run the reviewer was looking at
        pa.field("decided_at", pa.timestamp("us"), nullable=False),
    ]
)

_DUCK = {
    pa.string(): "VARCHAR",
    pa.decimal128(18, 2): "DECIMAL(18,2)",
    pa.date32(): "DATE",
    pa.int64(): "BIGINT",
    pa.float64(): "DOUBLE",
    pa.timestamp("us"): "TIMESTAMP",
}


def ddl(table: str, schema: pa.Schema) -> str:
    """``CREATE TABLE`` statement for a results schema in DuckDB."""
    cols = ", ".join(
        f'"{f.name}" {_DUCK[f.type]}' + ("" if f.nullable else " NOT NULL") for f in schema
    )
    return f'CREATE TABLE "{table}" ({cols})'
