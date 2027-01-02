"""DCI-11 Blank and unused columns in the Disbursement register: one line per received column
that is blank on some or all loans, holds one value on every loan, or repeats another column."""

from __future__ import annotations

from bcfee.checks.engine import received_columns
from bcfee.dictionary import load_dictionary
from bcfee.types import quote_ident, sql_str

REQUIRES = ["disbursements"]
POPULATION = "SELECT count(*) FROM silver_disbursements"
#: Columns that should come from different people or sources: equal on every loan, one of
#: them adds nothing.
PAIRS = (
    ("submitted_by", "disbursed_by"),
    ("submitted_by", "disbursing_employee_id"),
    ("customer_classification", "purpose"),
)


def run(ctx) -> str:
    got = received_columns(ctx.engagement).get("disbursements", set())
    cols = [c.name for c in load_dictionary().report("disbursements").columns if c.name in got]
    agg = ["count(*) AS _n"]
    lines = []
    for i, c in enumerate(cols):
        q = quote_ident(c)
        agg += [
            f"count({q}) AS n{i}",
            f"min(CAST({q} AS VARCHAR)) = max(CAST({q} AS VARCHAR)) AS o{i}",
        ]
        lines.append(
            f"SELECT {sql_str('disbursements.' + c)} AS entity_id, _n - n{i} AS actual, "
            f"round(100.0 * (_n - n{i}) / _n, 2) AS blank_pct, "
            f"CASE WHEN n{i} = 0 THEN 'blank on every loan' "
            f"WHEN o{i} AND _n > 1 THEN 'the same value on every loan' "
            f"ELSE 'blank on some loans' END AS reason, "
            f"CASE WHEN n{i} > 0 AND o{i} AND _n > 1 THEN 'Low' ELSE 'Medium' END AS severity "
            f"FROM b WHERE n{i} < _n OR (o{i} AND _n > 1)"
        )
    for j, (a, c) in enumerate(p for p in PAIRS if set(p) <= got):
        x, y = quote_ident(a), quote_ident(c)
        agg.append(f"count(*) FILTER (WHERE {x} IS DISTINCT FROM {y}) AS p{j}, count({x}) AS q{j}")
        lines.append(
            f"SELECT {sql_str(f'disbursements.{c}|same as {a}')}, _n, NULL, "
            f"{sql_str(f'the same as {a} on every loan')}, 'Low' FROM b WHERE p{j} = 0 AND q{j} > 0"
        )
    return (
        f"WITH b AS MATERIALIZED (SELECT {', '.join(agg)} FROM silver_disbursements) "
        "SELECT entity_id, 'column' AS entity_type, 0 AS expected, actual, blank_pct, reason, "
        f"severity FROM ({' UNION ALL '.join(lines)})"
    )
