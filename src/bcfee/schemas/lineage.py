"""Lineage columns carried on every Bronze and Silver row.

They let any number in a working paper trace back to one row of one client file.
"""

import pyarrow as pa

LINEAGE_COLUMNS: dict[str, pa.DataType] = {
    "_load_id": pa.string(),  # manifest load that wrote the row
    "_source_file": pa.string(),  # original file name as received
    "_source_hash": pa.string(),  # SHA-256 of the original file
    "_sheet": pa.string(),  # worksheet name for XLSX, NULL otherwise
    "_row_no": pa.int64(),  # 1-based row number in the source file
    "_tape_date": pa.date32(),  # as_on_date the file was loaded for
    "_loaded_at": pa.timestamp("us"),
}
