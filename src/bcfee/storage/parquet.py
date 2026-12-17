"""Write Parquet files with the project's settings: zstd level 3, ~1M-row row groups,
statistics on (DuckDB's default), written once."""

from __future__ import annotations

import os
from pathlib import Path

import duckdb

from bcfee.types import sql_str

COMPRESSION = "zstd"
COMPRESSION_LEVEL = 3
#: DuckDB's own default. Each writer thread holds a row group in memory, so larger groups
#: multiply memory by the number of cores on big loads, and were slower to write too.
ROW_GROUP_SIZE = 122_880


class LayerWriteError(RuntimeError):
    """Raised when a write would overwrite an existing layer file."""


def copy_options() -> str:
    return (
        f"FORMAT parquet, COMPRESSION {COMPRESSION}, "
        f"COMPRESSION_LEVEL {COMPRESSION_LEVEL}, ROW_GROUP_SIZE {ROW_GROUP_SIZE}"
    )


def write_query(con: duckdb.DuckDBPyConnection, query: str, path: Path) -> int:
    """Write the result of ``query`` to ``path`` and return the number of rows.

    Layer files are immutable: writing to an existing path raises :class:`LayerWriteError`.
    The file is written to a temporary name and renamed, so a crash never leaves a partial
    file under the final name.
    """
    path = Path(path)
    if path.exists():
        raise LayerWriteError(f"{path} already exists; layer files are written once")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    try:
        out = con.execute(f"COPY ({query}) TO {sql_str(str(tmp))} ({copy_options()})").fetchall()
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, path)
    if out and out[0] and isinstance(out[0][0], int):
        return out[0][0]  # COPY reports the rows it wrote: no need to read the file back
    return con.execute(
        f"SELECT count(*) FROM read_parquet({sql_str(str(path))}, hive_partitioning=false)"
    ).fetchall()[0][0]
