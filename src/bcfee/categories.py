"""Categories: the client's own values mapped to the standard ones the tests use.

A test can only read ``SUCCESS`` or ``NPA``; a client's file says ``Txn OK`` or ``SUB``. The
auditor maps each value once, in the *Map categories* window on Column mapping. The map is kept
in ``settings.yaml`` (``categories: {"portfolio.asset_class": {"SUB": "NPA"}}``) and applied in
the ``silver_<report>`` views, so a change applies at once and no layer file is rewritten.

A standard column the file does not carry can come from another column of it
(:data:`SOURCES`): the product from the business vertical, the asset class from the NPA
category, the book status (live, written off, sold, closed) from the product
category. Nothing is mapped until the auditor saves it; :data:`LIKELY` only pre-selects.
"""

from __future__ import annotations

import re
from typing import Any

from bcfee.dictionary import Dictionary, load_dictionary
from bcfee.storage.engagement import Engagement
from bcfee.types import DataType, quote_ident, sql_str

#: Standard column -> the additional column of the client's file it can be read from.
SOURCES: dict[str, str] = {
    "portfolio.product_type": "business_vertical",
    "portfolio.asset_class": "npa_category",
    "portfolio.book_status": "product_category_new",
}

#: Values with one ordinary meaning (the RBI asset classes), offered as the first choice.
LIKELY: dict[str, dict[str, str]] = {
    "portfolio.asset_class": {
        **dict.fromkeys(("STD", "REGULAR", "SMA", "SMA0", "SMA1", "SMA2"), "STANDARD"),
        **dict.fromkeys(
            ("SUB", "SUBSTANDARD", "SUB-STANDARD", "DB1", "DB2", "DB3", "DOUBTFUL", "LOS", "LOSS"),
            "NPA",
        ),
    },
    "disbursements.disbursement_mode": {
        **dict.fromkeys(("CASHLESS", "NEFT", "IMPS", "RTGS", "UPI", "BANK"), "BANK_TRANSFER"),
    },
}

#: First choices by the wording of the value.
LIKELY_WORDS: dict[str, tuple[tuple[str, str], ...]] = {
    "portfolio.book_status": (
        (r"WRIT.{0,3}\s*-?OFF|WRITTEN|LOAN\s*WO|\bWO\b", "WRITTEN_OFF"),
        (r"^ARC\b|^ARC_|\bSOLD\b", "SOLD"),
        (r"CLOSED", "CLOSED"),
        (r"^ADVANCES?$", "LIVE"),
    ),
}

MAX_VALUES = 300

#: The product of the Disbursement register. Its blanks can be mapped too, and it is shown next
#: to what the Portfolio file calls the same loans.
REGISTER_PRODUCT = "disbursements.product_type"


def likely(key: str, value: str) -> str | None:
    words = LIKELY_WORDS.get(key, ())
    return LIKELY.get(key, {}).get(value) or next(
        (s for p, s in words if re.search(p, value)), None
    )


def norm(value: Any) -> str:
    return " ".join(str(value or "").upper().split())


def _norm_sql(column: str) -> str:
    c = quote_ident(column)
    return f"coalesce(upper(regexp_replace(trim({c}), '\\s+', ' ', 'g')), '')"


def allowed(d: Dictionary, key: str) -> tuple[str, ...]:
    """The standard categories of ``report.column``; empty when it is not a category."""
    report, _, column = key.partition(".")
    try:
        c = d.report(report).column(column)
    except KeyError:
        return ()
    return c.allowed_values if c.data_type is DataType.CODE else ()


def validate(maps: dict[str, dict[str, str]] | None) -> dict[str, dict[str, str]]:
    """Clean a saved map: normalised values, blanks dropped, only standard categories."""
    d = load_dictionary()
    out: dict[str, dict[str, str]] = {}
    for key, values in (maps or {}).items():
        ok = allowed(d, key)
        if not ok:
            raise ValueError(f"{key} has no standard categories")
        clean = {norm(v): str(std).upper() for v, std in (values or {}).items() if std}
        bad = sorted(set(clean.values()) - set(ok))
        if bad:
            raise ValueError(f"{key} must be one of {', '.join(ok)}, not {', '.join(bad)}")
        if key not in SOURCES:  # a value that already is the standard one needs no entry
            clean = {v: std for v, std in clean.items() if v != std}
        if clean:
            out[key] = clean
    return out


def saved(e: Engagement) -> dict[str, dict[str, str]]:
    from bcfee.settings import load_settings

    return load_settings(e)["categories"]


def changed(e: Engagement, used: dict | None) -> bool:
    """Whether the map is another one than a run ``used`` (``None``: not recorded then)."""
    return bool(saved(e)) if used is None else used != saved(e)


def filled(e: Engagement, report: str) -> set[tuple[str, str]]:
    """``(source column, standard column)`` pairs the auditor's map fills for ``report``."""
    return {
        (src, key.partition(".")[2])
        for key, src in SOURCES.items()
        if key.startswith(report + ".") and saved(e).get(key)
    }


def _lookup(column: str, values: dict[str, str]) -> str:
    """SQL for the standard category of the label in ``column``; NULL where it has none."""
    if not values:
        return "CAST(NULL AS VARCHAR)"
    pairs = ", ".join(f"{sql_str(v)}: {sql_str(std)}" for v, std in values.items())
    return f"(MAP {{{pairs}}})[{_norm_sql(column)}]"


def apply(e: Engagement, report: str, query: str) -> str:
    """``query`` (a report's typed rows) with the auditor's categories in place."""
    parts = []
    for key, values in saved(e).items():
        rep, _, column = key.partition(".")
        if rep != report:
            continue
        own = quote_ident(column)
        # One map lookup: a CASE would clean the label again for every value it compares.
        named = {v: c for v, c in values.items() if v or key not in SOURCES}
        expr = f"coalesce({_lookup(column, named)}, {own})"
        if key in SOURCES:
            expr = f"coalesce({expr}, {_lookup(SOURCES[key], values)})"
        parts.append(f"{expr} AS {own}")
    return f"SELECT * REPLACE ({', '.join(parts)}) FROM ({query})" if parts else query


def listing(e: Engagement, con) -> list[dict[str, Any]]:
    """Every category column in the loaded files: each value received with its rows, the
    standard category it stands for and, when none is saved, a likely one. ``todo`` counts the
    values the tests cannot read yet."""
    from bcfee.intake.mapping import loaded_columns
    from bcfee.storage.manifest import Manifest

    d = load_dictionary()
    maps = saved(e)
    loads: dict[str, list] = {}
    for r in Manifest.read(e).current_loads():
        if r.status == "silver" and r.silver_path:
            loads.setdefault(r.report, []).append(r)
    out = []
    for spec in d.reports:
        recs = loads.get(spec.slug)
        if not recs:
            continue
        heads: dict[str, str] = {}
        for r in recs:
            heads |= loaded_columns(r.mapping)
        files = ", ".join(sql_str(str(e.absolute(r.silver_path))) for r in recs)
        src = f"read_parquet([{files}], union_by_name=true, hive_partitioning=false)"
        for c in spec.columns:
            key = f"{spec.slug}.{c.name}"
            ok = allowed(d, key)
            read = c.name if c.name in heads else SOURCES.get(key)
            if not ok or read not in heads:
                continue
            derived = read != c.name
            rows = con.execute(
                f"SELECT {_norm_sql(read)} AS v, count(*) FROM {src} GROUP BY 1 "
                f"ORDER BY 2 DESC, 1 LIMIT {MAX_VALUES}"
            ).fetchall()
            total = sum(n for _, n in rows) or 1
            values = []
            for v, n in rows:
                if not v and not derived and key != REGISTER_PRODUCT:
                    continue
                std = maps.get(key, {}).get(v) or (v if v in ok and not derived else None)
                values.append(
                    {
                        "value": v,
                        "rows": n,
                        "share": round(100.0 * n / total, 1),
                        "standard": std,
                        "likely": None if std else (v if v in ok else likely(key, v)),
                    }
                )
            blanks = key == REGISTER_PRODUCT  # loans without a product there: to be mapped too
            todo = [x for x in values if (x["value"] or blanks) and not x["standard"]]
            out.append(
                {
                    "key": key,
                    "report": spec.slug,
                    "report_name": spec.name,
                    "column": c.name,
                    "about": c.description,
                    "heading": heads[read],
                    "derived": derived,
                    "options": ok,
                    "values": values,
                    "todo": len(todo),
                    "todo_rows": sum(x["rows"] for x in todo),
                }
            )
    _add_portfolio_names(e, con, out, loads, maps)
    first = (*SOURCES, REGISTER_PRODUCT)
    out.sort(key=lambda x: (x["key"] not in first, not x["todo"], x["column"] != "product_type",
                            x["report"] != "portfolio"))  # fmt: skip
    return out


def _add_portfolio_names(e: Engagement, con, out, loads, maps) -> None:
    """Give each product label of the register ``also``: the Portfolio file's own labels of the
    same loans (``{value, rows, standard}``), so that both are mapped to one product."""
    reg = next((c for c in out if c["key"] == REGISTER_PRODUCT), None)
    own = next((c for c in out if c["key"] == "portfolio.product_type"), None)
    if not reg or not own:
        return
    read = SOURCES["portfolio.product_type"] if own["derived"] else "product_type"

    def src(report: str) -> str:
        files = ", ".join(sql_str(str(e.absolute(r.silver_path))) for r in loads[report])
        return f"read_parquet([{files}], union_by_name=true, hive_partitioning=false)"

    rows = con.execute(
        "SELECT r.v, p.v, count(DISTINCT r.lan) AS n FROM "
        f"(SELECT lan, {_norm_sql('product_type')} AS v FROM {src('disbursements')}) r JOIN "
        f"(SELECT lan, {_norm_sql(read)} AS v FROM {src('portfolio')}) p ON p.lan = r.lan "
        "GROUP BY ALL ORDER BY n DESC"
    ).fetchall()
    std = {x["value"]: x["standard"] for x in own["values"]}
    for value in reg["values"]:
        value["also"] = [
            {"value": p, "rows": n, "standard": std.get(p)}
            for v, p, n in rows
            if v == value["value"]
        ][:5]
        if not value["standard"] and value["also"]:
            value["likely"] = value["also"][0]["standard"] or value["likely"]
