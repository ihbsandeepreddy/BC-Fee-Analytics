"""Auditor dispositions of exceptions (blueprint module M8).

Results files are written once, so decisions live in their own append-only log:
``review/dispositions/part-<stamp>-<id>.parquet`` (``bcfee.schemas.DISPOSITIONS_SCHEMA``).
The latest decision per ``(check_ref, entity_id)`` wins and carries over to later runs that
flag the same entity again.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from bcfee.schemas import DISPOSITIONS_SCHEMA, Disposition
from bcfee.storage import Engagement
from bcfee.storage.parquet import COMPRESSION, COMPRESSION_LEVEL
from bcfee.types import sql_str


def dispositions_dir(e: Engagement) -> Path:
    return e.root / "review" / "dispositions"


def record(
    e: Engagement,
    items: Iterable[tuple[str, str]],
    status: Disposition | str,
    reviewer: str,
    comment: str | None = None,
    run_id: str | None = None,
) -> Path | None:
    """Record one decision for each ``(check_ref, entity_id)`` in ``items``.

    Writes a new part file (never edits an old one) and returns its path, or ``None`` when
    ``items`` is empty.
    """
    status = Disposition(status)
    if not reviewer or not reviewer.strip():
        raise ValueError("reviewer is required")
    now = datetime.now(UTC).replace(tzinfo=None)
    rows = [
        {
            "check_ref": ref,
            "entity_id": str(ent),
            "status": status.value,
            "reviewer": reviewer.strip(),
            "comment": comment,
            "run_id": run_id,
            "decided_at": now,
        }
        for ref, ent in items
    ]
    if not rows:
        return None
    d = dispositions_dir(e)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"part-{now:%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex[:8]}.parquet"
    pq.write_table(
        pa.Table.from_pylist(rows, schema=DISPOSITIONS_SCHEMA),
        out,
        compression=COMPRESSION,
        compression_level=COMPRESSION_LEVEL,
    )
    return out


def latest(e: Engagement) -> pa.Table:
    """The current decision per ``(check_ref, entity_id)``."""
    files = sorted(dispositions_dir(e).glob("part-*.parquet"))
    if not files:
        return DISPOSITIONS_SCHEMA.empty_table()
    lst = "[" + ", ".join(sql_str(str(f)) for f in files) + "]"
    con = duckdb.connect()
    try:
        t = con.sql(
            f"""SELECT * EXCLUDE (filename)
                FROM read_parquet({lst}, hive_partitioning=false, filename=true)
                QUALIFY row_number() OVER (PARTITION BY check_ref, entity_id
                                           ORDER BY decided_at DESC, filename DESC) = 1"""
        ).to_arrow_table()
    finally:
        con.close()
    return t.select(DISPOSITIONS_SCHEMA.names).cast(DISPOSITIONS_SCHEMA)
