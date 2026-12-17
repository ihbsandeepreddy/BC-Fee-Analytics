"""How much memory and how many threads DuckDB may use, for every connection the app opens.

Defaults: ``BCFEE_MEMORY_LIMIT`` (else 2 GB) and every processor. The System screen changes
them at run time (:func:`bcfee.tools.set_engine_limits`). Data larger than the memory limit
spills to disk instead of failing.
"""

from __future__ import annotations

import os

import duckdb

MEMORY_LIMIT = os.environ.get("BCFEE_MEMORY_LIMIT") or "2GB"
THREADS = os.cpu_count() or 4


def config() -> dict[str, object]:
    return {"memory_limit": MEMORY_LIMIT, "threads": THREADS}


def apply(con: duckdb.DuckDBPyConnection) -> duckdb.DuckDBPyConnection:
    """Set the limits on an open connection; returns it."""
    con.execute(f"SET memory_limit = '{MEMORY_LIMIT}'").fetchall()
    con.execute(f"SET threads = {int(THREADS)}").fetchall()
    return con
