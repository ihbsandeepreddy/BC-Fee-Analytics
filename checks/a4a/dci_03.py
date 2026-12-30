"""DCI-03 Blanks and invalid values.

For each report the program names, count per Core / Key column: blanks, values outside the
allowed list of the standard column names, amounts at or below zero (CLOSING_POS below
zero) and negative DPD. One exception per report, column and problem, with the count and
up to five example keys.
"""

from __future__ import annotations

from bcfee.dictionary import load_dictionary
from bcfee.types import DataType, quote_ident, sql_str

REQUIRES = ["portfolio"]
REPORTS = (
    "portfolio",
    "collections",
    "accounts_opened",
    "cash_transactions",
    "insurance",
    "scheme_enrolments",
)
#: Amounts that must be above zero (CLOSING_POS may be zero, not negative).
POSITIVE = {"collection_amount", "transaction_amount", "disbursement_amount", "opening_amount"}
NON_NEGATIVE = {"closing_pos", "dpd", "dpd_month_start"}
POPULATION = "SELECT " + " + ".join(f"(SELECT count(*) FROM silver_{r})" for r in REPORTS)


def run(ctx) -> str:
    d = load_dictionary()
    parts = []
    for slug in REPORTS:
        r = d.report(slug)
        key = " || '|' || ".join(f"coalesce(CAST({quote_ident(k)} AS VARCHAR), '')" for k in r.key_columns)
        for c in r.columns:
            if c.additional or c.required.value == "N" and not c.allowed_values and c.name not in NON_NEGATIVE:
                continue
            col = quote_ident(c.name)
            tests = [("blank", f"{col} IS NULL")]
            if c.allowed_values:
                vals = ", ".join(sql_str(v) for v in c.allowed_values)
                tests.append(("value not allowed", f"{col} IS NOT NULL AND {col} NOT IN ({vals})"))
            if c.name in POSITIVE:
                tests.append(("zero or negative", f"{col} <= 0"))
            elif c.name in NON_NEGATIVE or c.data_type is DataType.INTEGER and "dpd" in c.name:
                tests.append(("negative", f"{col} < 0"))
            for label, cond in tests:
                parts.append(
                    f"SELECT {sql_str(slug + '.' + c.name + '|' + label)} AS entity_id, "
                    f"{sql_str(slug)} AS source_report, count(*) AS actual, 0 AS expected, "
                    f"{sql_str(label)} AS reason, "
                    f"string_agg({key}, ', ' ORDER BY _row_no) FILTER (WHERE _rn <= 5) AS examples, "
                    f"min(_row_no) AS source_row_no "
                    f"FROM (SELECT *, row_number() OVER (ORDER BY _row_no) AS _rn "
                    f"FROM silver_{slug} WHERE {cond}) HAVING count(*) > 0"
                )
    return (
        "SELECT *, 'column' AS entity_type, "
        "CASE WHEN reason = 'value not allowed' OR reason LIKE 'neg%' OR reason LIKE 'zero%' "
        "THEN 'High' ELSE 'Medium' END AS severity FROM ("
        + " UNION ALL ".join(parts)
        + ")"
    )
