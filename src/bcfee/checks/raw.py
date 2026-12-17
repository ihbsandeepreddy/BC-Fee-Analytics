"""Read raw (pre-tokenisation) values from Bronze for checks that Silver cannot answer.

Silver replaces PII with HMAC tokens, so a format test on a PAN or mobile number (DCI-06)
or an age computed from the date of birth (DL-12) has to look at the value as received.
These helpers build SQL over the ``bronze_<report>`` view using the header mapping that
intake recorded for the load. The raw value is only ever used inside the query: check
outputs carry the key and a yes/no or a derived number (an age), never the PII itself.
"""

from __future__ import annotations

from bcfee.dictionary import load_dictionary
from bcfee.storage import Manifest
from bcfee.types import cast_sql, quote_ident, sql_str

_LOADED = {"exact", "global", "confirmed"}


class DataNotAvailable(Exception):  # noqa: N818 - reads as a status, not an error
    """Raised by a check whose data is missing: the check is marked *Not run*."""


def bronze_sql(ctx, report: str, columns: list[str], keys: list[str] | None = None) -> str:
    """``SELECT <keys>, <columns>`` over the current Bronze loads of ``report``.

    Keys are read from Silver-typed casts of their Bronze headers; ``columns`` are returned
    as typed values (dates parsed with the format detected at intake) under their standard
    names. Columns the client file lacked come back NULL.
    """
    d = load_dictionary()
    spec = d.report(report)
    keys = keys if keys is not None else list(spec.key_columns)
    m = Manifest.read(ctx.engagement)
    loads = [r for r in m.current_loads(spec.slug) if r.status == "silver"]
    if not loads:
        raise DataNotAvailable(f"{spec.slug} not received")
    parts = []
    for rec in loads:
        src = {cm.standard: cm.source for cm in rec.mapping if cm.standard and cm.method in _LOADED}
        sel = []
        for name in keys + columns:
            c = spec.column(name)
            if name in src:
                raw = quote_ident(src[name])
                fmt = rec.date_formats.get(name)
                sel.append(f"{cast_sql(raw, c.data_type, name, fmt)} AS {quote_ident(name)}")
            else:
                sel.append(f"CAST(NULL AS {c.physical_type}) AS {quote_ident(name)}")
        parts.append(
            f"SELECT {', '.join(sel)}, _row_no, _load_id FROM bronze_{spec.slug} "
            f"WHERE _load_id = {sql_str(rec.load_id)}"
        )
    return " UNION ALL BY NAME ".join(f"({p})" for p in parts)
