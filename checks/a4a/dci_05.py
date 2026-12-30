"""DCI-05 Blank cells by column: one line per Portfolio column that is blank on some or all
loans of the live book, with the count and share."""

from __future__ import annotations

from bcfee.dictionary import load_dictionary
from bcfee.types import quote_ident, sql_str

REQUIRES = ["portfolio"]
POPULATION = "SELECT count(*) FROM v_portfolio WHERE is_live"
#: Blank by nature on most loans, or the auditor's own mapping (see CategoryGap in the app).
EXPECTED = {
    "npa_tagging_date", "npa_flag_removal_date", "write_off_flag", "book_status", "customer_name",
    "product_type", "asset_class", "report_month",
}  # fmt: skip


def run(ctx) -> str:
    cols = [c.name for c in load_dictionary().report("portfolio").columns if c.name not in EXPECTED]
    blanks = ", ".join(f"count(*) - count({quote_ident(c)}) AS {quote_ident(c)}" for c in cols)
    names = ", ".join(quote_ident(c) for c in cols)
    empty = sql_str("no value on any live loan")
    return (
        f"WITH b AS (SELECT count(*) AS _n, {blanks} FROM v_portfolio WHERE is_live), "
        f"u AS (UNPIVOT b ON {names} INTO NAME col VALUE n) "
        "SELECT 'portfolio.' || col AS entity_id, 'column' AS entity_type, 0 AS expected, "
        "n AS actual, round(100.0 * n / _n, 2) AS blank_pct, "
        f"CASE WHEN n = _n THEN {empty} ELSE 'blank on some live loans' END AS reason, "
        "CASE WHEN n = _n THEN 'Low' ELSE 'Medium' END AS severity FROM u WHERE n > 0"
    )
