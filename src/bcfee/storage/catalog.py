"""``catalog.duckdb``: DuckDB views over the current Parquet files of an engagement.

Views created by :func:`refresh_catalog`:

* ``bronze_<report>``   all current Bronze loads of a report (VARCHAR columns + lineage)
* ``silver_<report>``   all current Silver loads, typed to the standard schema + lineage.
                        Exists for **every** report; it is empty (but typed) when the
                        report has not been received, so SQL checks always compile.
* ``rejects_<report>``  rows routed out of Silver, with the reason
* ``loads``             the manifest as a table (one row per load, current or superseded)
* ``exceptions`` / ``check_runs``  all Results files, when any exist

The catalog only holds views and the ``loads`` table, so it can be deleted and rebuilt
from the folder at any time. Paths are absolute: :func:`open_catalog` refreshes it, which
keeps it valid after the engagement folder is moved.
"""

from __future__ import annotations

import json

import duckdb

from bcfee.dictionary import Dictionary, load_dictionary
from bcfee.schemas.lineage import LINEAGE_COLUMNS
from bcfee.storage.engagement import Engagement
from bcfee.storage.manifest import Manifest
from bcfee.types import quote_ident, sql_str

# Layer folders are named like ``as_on_date=2026-12-31``; DuckDB must not read those as
# hive partitions, or the folder name would replace a report's own ``as_on_date`` column.
_READ = "union_by_name=true, hive_partitioning=false"

_LINEAGE_DUCK = {
    "_load_id": "VARCHAR",
    "_source_file": "VARCHAR",
    "_source_hash": "VARCHAR",
    "_sheet": "VARCHAR",
    "_row_no": "BIGINT",
    "_tape_date": "DATE",
    "_loaded_at": "TIMESTAMP",
}
assert set(_LINEAGE_DUCK) == set(LINEAGE_COLUMNS)


def _file_list(e: Engagement, rels: list[str]) -> str:
    return "[" + ", ".join(sql_str(str(e.absolute(r))) for r in rels) + "]"


def _empty_silver(report) -> str:
    cols = [f"CAST(NULL AS {c.physical_type}) AS {quote_ident(c.name)}" for c in report.columns]
    cols += [f"CAST(NULL AS {t}) AS {quote_ident(n)}" for n, t in _LINEAGE_DUCK.items()]
    return f"SELECT {', '.join(cols)} WHERE FALSE"


def refresh_catalog(
    e: Engagement,
    dictionary: Dictionary | None = None,
    con: duckdb.DuckDBPyConnection | None = None,
) -> None:
    """(Re)create every view in the engagement's catalog from the manifest."""
    d = dictionary or load_dictionary()
    own = con is None
    con = con or duckdb.connect(str(e.catalog_path))
    try:
        m = Manifest.read(e)
        for report in d.reports:
            loads = m.current_loads(report.slug)
            bronze = [r.bronze_path for r in loads]
            silver = [r.silver_path for r in loads if r.silver_path]
            rejects = [r.rejects_path for r in loads if r.rejects_path]
            s = report.slug
            if bronze:
                con.execute(
                    f"CREATE OR REPLACE VIEW {quote_ident('bronze_' + s)} AS SELECT * FROM "
                    f"read_parquet({_file_list(e, bronze)}, {_READ})"
                )
            else:
                con.execute(f"DROP VIEW IF EXISTS {quote_ident('bronze_' + s)}")
            if silver:
                # union_by_name fills columns a client file lacked with typed NULLs; the
                # explicit select pins the column order and types to the dictionary.
                cols = [
                    f"CAST({quote_ident(c.name)} AS {c.physical_type}) AS {quote_ident(c.name)}"
                    for c in report.columns
                ] + [quote_ident(n) for n in _LINEAGE_DUCK]
                src = f"read_parquet({_file_list(e, silver)}, {_READ})"
                con.execute(
                    f"CREATE OR REPLACE VIEW {quote_ident('silver_' + s)} AS "
                    f"SELECT {', '.join(cols)} FROM {src}"
                )
            else:
                view = quote_ident("silver_" + s)
                con.execute(f"CREATE OR REPLACE VIEW {view} AS {_empty_silver(report)}")
            if rejects:
                con.execute(
                    f"CREATE OR REPLACE VIEW {quote_ident('rejects_' + s)} AS SELECT * FROM "
                    f"read_parquet({_file_list(e, rejects)}, {_READ})"
                )
            else:
                con.execute(f"DROP VIEW IF EXISTS {quote_ident('rejects_' + s)}")

        con.execute("DROP TABLE IF EXISTS loads")
        con.execute(
            "CREATE TABLE loads (load_id VARCHAR, report VARCHAR, as_on_date DATE, "
            "source_name VARCHAR, sha256 VARCHAR, status VARCHAR, rows_bronze BIGINT, "
            "rows_silver BIGINT, rows_rejected BIGINT, duplicate_keys BIGINT, "
            "missing_required VARCHAR[], control_totals JSON, loaded_at TIMESTAMP, "
            "is_current BOOLEAN)"
        )
        for r in m.loads:
            con.execute(
                "INSERT INTO loads VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    r.load_id,
                    r.report,
                    r.as_on_date,
                    r.source_name,
                    r.sha256,
                    r.status,
                    r.rows_bronze,
                    r.rows_silver,
                    r.rows_rejected,
                    r.duplicate_keys,
                    r.missing_required,
                    json.dumps({k: str(v) for k, v in r.control_totals.items()}),
                    r.loaded_at,
                    r.current,
                ],
            )

        for name in ("exceptions", "check_runs"):
            files = sorted(e.root.glob(f"results/run_id=*/{name}.parquet"))
            if files:
                lst = "[" + ", ".join(sql_str(str(f)) for f in files) + "]"
                con.execute(
                    f"CREATE OR REPLACE VIEW {name} AS SELECT * FROM read_parquet({lst}, {_READ})"
                )
            else:
                con.execute(f"DROP VIEW IF EXISTS {name}")
    finally:
        if own:
            con.close()


def open_catalog(
    e: Engagement, dictionary: Dictionary | None = None, read_only: bool = False
) -> duckdb.DuckDBPyConnection:
    """Refresh the catalog and return a connection to it."""
    refresh_catalog(e, dictionary)
    return duckdb.connect(str(e.catalog_path), read_only=read_only)
