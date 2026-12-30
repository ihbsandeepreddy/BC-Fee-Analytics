"""Month on month: how the portfolio and the BC fee moved from one monthly file to the next.

The same tables are the *Month on month* sheet of the workbook and the tab of MIS and Charts.
They read ``v_moves`` and ``v_fee_moves`` (see :mod:`bcfee.checks.sql`), which are empty until
two monthly Portfolio files are loaded; the tests CTT-05 to CTT-13 flag what is out of line."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import duckdb

STANDARD = "('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90')"
BUCKETS = ["DPD 0", "DPD 1-30", "DPD 31-60", "DPD 61-90", "DPD above 90", "Written off", "Sold",
           "Closed", "Not in the file"]  # fmt: skip
#: Most rows of one table on the sheet and the screen (the pools of a book number about 45).
MOST = 200


@dataclass
class Table:
    key: str
    title: str
    note: str
    cols: list[tuple[str, str]]  # heading, kind: text | month | int | amount | num
    rows: list[list[Any]] = field(default_factory=list)


def _pos(side: str, where: str) -> str:
    return f"coalesce(sum(pos_{side}) FILTER (WHERE {where}), 0)"


_NPA_NOW = "100.0 * " + _pos("after", "moved_to = 'DPD above 90'") + " / nullif(" + _pos(
    "after", "moved_to LIKE 'DPD%'") + ", 0)"  # fmt: skip
_NPA_WAS = "100.0 * " + _pos("before", "moved_from = 'DPD above 90'") + " / nullif(" + _pos(
    "before", "moved_from LIKE 'DPD%'") + ", 0)"  # fmt: skip


def _aum(group: str) -> str:
    was, now = f"moved_from IN {STANDARD}", f"moved_to IN {STANDARD}"
    return f"""
      SELECT *, closing - opening - new_loans + to_npa - from_npa + gone AS repaid FROM (
        SELECT month, {group}, {_pos("before", was)} AS opening,
               {_pos("after", f"moved_from = 'New loan' AND {now}")} AS new_loans,
               {_pos("before", f"{was} AND moved_to = 'DPD above 90'")} AS to_npa,
               {_pos("after", f"moved_from = 'DPD above 90' AND {now}")} AS from_npa,
               {_pos("before", f"{was} AND moved_to IN ('Written off', 'Sold')")} AS gone,
               {_pos("after", now)} AS closing
        FROM v_moves GROUP BY ALL)"""


def _npa(key: str, title: str, group: str) -> tuple[Table, str]:
    head = [("Month", "month"), (title, "text"), ("Live POS", "amount"),
            ("90+ DPD POS", "amount"), ("90+ DPD % last month", "num"), ("90+ DPD %", "num"),
            ("Change (points)", "num")]  # fmt: skip
    q = f"""
      SELECT month, g, pos, npa, round(was, 2), round(now, 2), round(now - was, 2) FROM (
        SELECT month, coalesce({group}, '(blank)') AS g,
               {_pos("after", "moved_to LIKE 'DPD%'")} AS pos,
               {_pos("after", "moved_to = 'DPD above 90'")} AS npa,
               {_NPA_WAS} AS was, {_NPA_NOW} AS now
        FROM v_moves GROUP BY ALL) ORDER BY month DESC, pos DESC"""
    name = f"90+ DPD % by {title.lower()}"
    return Table(key, name, "Share of the live book above 90 DPD (CTT-07).", head), q


def _specs() -> list[tuple[Table, str]]:
    change = "round(100.0 * ({0} - lag({0}) OVER (ORDER BY month)) / nullif(lag({0}) OVER (ORDER BY month), 0), 1)"  # noqa: E501
    moves = ", ".join(
        f"coalesce(sum(pos_before) FILTER (WHERE moved_to = '{b}'), 0)" for b in BUCKETS
    )
    order = " ".join(f"WHEN '{b}' THEN {i}" for i, b in enumerate(BUCKETS))
    return [
        (Table("aum", "Standard AUM", "Opening + new loans - moved to NPA + back from NPA - "
               "written off or sold + repayments and other changes = closing (CTT-05).",
               [("Month", "month"), ("Product", "text"), ("Opening", "amount"),
                ("New loans", "amount"), ("Moved to NPA", "amount"), ("Back from NPA", "amount"),
                ("Written off or sold", "amount"), ("Repayments and other", "amount"),
                ("Closing", "amount"), ("Change %", "num")]),
         f"SELECT month, product_type, opening, new_loans, -to_npa, from_npa, -gone, repaid, "
         f"closing, round(100.0 * (closing - opening) / nullif(opening, 0), 1) "
         f"FROM ({_aum('product_type')}) ORDER BY month DESC, closing DESC"),
        (Table("disbursed", "Disbursements", "By month of the disbursement date, from the latest "
               "file or register, so one file is enough (CTT-06). Last 13 months.",
               [("Month", "month"), ("Loans", "int"), ("Amount", "amount"),
                ("Average loan", "amount"), ("Change in loans %", "num"),
                ("Change in amount %", "num")]),
         f"""SELECT month, loans, amount, round(amount / loans, 0), {change.format("loans")},
                    {change.format("amount")} FROM (
               SELECT tranche AS month, count(*) AS loans, sum(disbursement_amount) AS amount
               FROM v_disb WHERE tranche <= (SELECT max(month) FROM v_months) GROUP BY ALL)
             ORDER BY month DESC LIMIT 13"""),
        _npa("npa_product", "Product", "product_type"),
        _npa("npa_state", "State", "upper(trim(state))"),
        (Table("buckets", "DPD movement in the latest month", "Principal outstanding last month, "
               "by the DPD bucket it was in (rows) and the one it moved to (columns) (CTT-08).",
               [("Last month", "text"), ("Loans", "int"), *((b, "amount") for b in BUCKETS)]),
         f"""SELECT moved_from, sum(loans), {moves} FROM v_moves
             WHERE month = (SELECT max(month) FROM v_moves)
               AND moved_from NOT IN ('New loan', 'Not in the file')
             GROUP BY moved_from ORDER BY CASE moved_from {order} END"""),
        (Table("collected", "Principal collected", "Principal paid in the month on loans that "
               "were live last month (CTT-09).",
               [("Month", "month"), ("Product", "text"), ("Opening POS", "amount"),
                ("Principal paid", "amount"), ("% of opening", "num")]),
         """SELECT month, product_type, sum(pos_before) AS p, sum(principal_moved),
                   round(100.0 * sum(principal_moved) / nullif(p, 0), 2)
            FROM v_moves WHERE moved_from LIKE 'DPD%' GROUP BY ALL ORDER BY month DESC, p DESC"""),
        (Table("loans", "Loan count", "Opening + new - left the live book + appeared - missing = "
               "closing. Appeared and missing loans need an explanation (CTT-10).",
               [("Month", "month"), ("Opening", "int"), ("New", "int"),
                ("Written off, sold, closed", "int"), ("Back to the live book", "int"),
                ("Appeared", "int"), ("Missing", "int"), ("Closing", "int")]),
         """SELECT month, sum(loans) FILTER (WHERE moved_from LIKE 'DPD%'),
                   coalesce(sum(loans) FILTER (WHERE moved_from = 'New loan'
                                                 AND moved_to LIKE 'DPD%'), 0),
                   coalesce(sum(loans) FILTER (WHERE moved_from LIKE 'DPD%'
                     AND moved_to IN ('Written off', 'Sold', 'Closed')), 0),
                   coalesce(sum(loans) FILTER (WHERE moved_to LIKE 'DPD%'
                     AND moved_from IN ('Written off', 'Sold', 'Closed')), 0),
                   coalesce(sum(loans) FILTER (WHERE moved_from = 'Not in the file'
                                                 AND moved_to LIKE 'DPD%'), 0),
                   coalesce(sum(loans) FILTER (WHERE moved_from LIKE 'DPD%'
                                                 AND moved_to = 'Not in the file'), 0),
                   coalesce(sum(loans) FILTER (WHERE moved_to LIKE 'DPD%'), 0)
            FROM v_moves GROUP BY ALL ORDER BY month DESC"""),
        (Table("fee", "Why the BC fee moved", "Base and performance fee (F1, F3, F7), every row "
               "counted. The four causes add up to the change (CTT-11).",
               [("Month", "month"), ("Product", "text"), ("Fee last month", "amount"),
                ("AUM", "amount"), ("Product and tranche mix", "amount"),
                ("Performance slab", "amount"), ("Days in the month", "amount"),
                ("Fee this month", "amount"), ("Change %", "num")]),
         """SELECT month, product_type, fee_before, due_to_aum, due_to_mix, due_to_slab,
                   due_to_days, fee, round(100.0 * (fee - fee_before) / nullif(fee_before, 0), 1)
            FROM v_fee_moves ORDER BY month DESC, fee DESC"""),
        (Table("slabs", "Performance slabs", "Tranches whose slab changed and the fee that "
               "depends on it (CTT-12, RFR-09).",
               [("Month", "month"), ("Product", "text"), ("Moved to a better slab", "int"),
                ("Fee gained", "amount"), ("Moved to a worse slab", "int"),
                ("Fee lost", "amount"), ("Same slab", "int")]),
         """SELECT month, product_type, count(*) FILTER (WHERE d > 0),
                   coalesce(sum(f) FILTER (WHERE d > 0), 0), count(*) FILTER (WHERE d < 0),
                   coalesce(-sum(f) FILTER (WHERE d < 0), 0), count(*) FILTER (WHERE d = 0)
            FROM (SELECT t.month, t.product_type, t.perf_pct - p.perf_pct AS d,
                         t.avg_std * (t.perf_pct - p.perf_pct) / 100 * t.days / 365 AS f
                  FROM v_tranche t JOIN v_months m ON m.month = t.month
                  JOIN v_tranche p ON p.month = m.prev_month AND p.product_type = t.product_type
                    AND p.branch_code = t.branch_code AND p.tranche = t.tranche
                  WHERE t.product_type IN ('MFI', 'BMS', 'BSS'))
            GROUP BY ALL ORDER BY month DESC, product_type"""),
        (Table("pools", "Written-off, sold and closed pools", "Loans and principal by label, "
               "latest month against the one before (CTT-13).",
               [("Label", "text"), ("Loans last month", "int"), ("Loans", "int"),
                ("POS last month", "amount"), ("POS", "amount"), ("Change in POS", "amount")]),
         """WITH b AS (
              SELECT month, coalesce(product_category_new, '(blank)') AS pool, count(*) AS loans,
                     sum(closing_pos) AS pos FROM v_portfolio WHERE NOT is_live GROUP BY ALL),
            m AS (SELECT month, prev_month FROM v_months ORDER BY month DESC LIMIT 1),
            c AS (SELECT * FROM b WHERE month = (SELECT month FROM m)),
            p AS (SELECT * FROM b WHERE month = (SELECT prev_month FROM m))
            SELECT coalesce(c.pool, p.pool), p.loans, c.loans, p.pos, c.pos AS now, c.pos - p.pos
            FROM c FULL OUTER JOIN p ON p.pool = c.pool ORDER BY now DESC NULLS LAST"""),
    ]  # fmt: skip


def months(con: duckdb.DuckDBPyConnection) -> list[Any]:
    return [m for (m,) in con.execute("SELECT month FROM v_months ORDER BY 1").fetchall()]


def tables(con: duckdb.DuckDBPyConnection) -> list[Table]:
    """Every table that has something to show."""
    out = []
    for t, q in _specs():
        t.rows = [list(r) for r in con.execute(f"SELECT * FROM ({q}) LIMIT {MOST}").fetchall()]
        if t.rows:
            out.append(t)
    return out


#: The movement of every branch: too long for a sheet, so a CSV file.
BRANCH_COLS = [
    ("Month", "month"), ("Branch", "text"), ("State", "text"), ("Loans", "int"),
    ("Opening Standard AUM", "amount"), ("New loans", "amount"), ("Moved to NPA", "amount"),
    ("Back from NPA", "amount"), ("Written off or sold", "amount"),
    ("Repayments and other", "amount"), ("Closing Standard AUM", "amount"),
    ("AUM change %", "num"), ("90+ DPD % last month", "num"), ("90+ DPD %", "num"),
    ("Principal paid", "amount"),
]  # fmt: skip


def branches(con: duckdb.DuckDBPyConnection) -> list[tuple]:
    return con.execute(
        f"""SELECT a.month, a.branch_code, b.state, b.loans, opening, new_loans, to_npa, from_npa,
                   gone, repaid, closing,
                   round(100.0 * (closing - opening) / nullif(opening, 0), 1),
                   round(b.was, 2), round(b.now, 2), b.paid
            FROM ({_aum("branch_code")}) a JOIN (
              SELECT month, branch_code, any_value(state) AS state,
                     sum(loans) FILTER (WHERE moved_to LIKE 'DPD%') AS loans,
                     {_NPA_WAS} AS was, {_NPA_NOW} AS now, sum(principal_moved) AS paid
              FROM v_moves GROUP BY ALL) b USING (month, branch_code)
            ORDER BY a.month DESC, a.branch_code"""
    ).fetchall()
