"""The Input reports reconciliation: the client's input reports summarised by month and
quarter in the layout of the team's Master Reco (product-wise POS, disbursements,
substandard POS, fee collected; principal and interest collected by DPD bucket; insurance
counts), with the variance of each quarter against the one before.

Everything here is read from the loaded reports; the workbook adds the quarter totals and
variances as Excel formulas. Amounts are in rupees here and in lakh on the sheet.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

import duckdb

#: DPD buckets of the collections block, from ``dpd_month_start``.
BUCKETS = (
    ("0-90 DPD Collection", 0, 90),
    ("91-180 DPD Collection", 91, 180),
    ("181-360 DPD Collection", 181, 360),
    ("> 360 DPD Collection", 361, None),
)
AGENTS_ROW = "> 360 DPD Collection - Through agents"
#: ``collected_by`` values that are the BC itself; anything else is an agent.
OWN_COLLECTORS = ("BFIL", "BC", "")

PRODUCT_METRICS = (
    "Opening POS",
    "Closing POS",
    "Disbursement Amount",
    "Substandard POS",
    "Average",
    "Count of Disbursement",
    "Fee Collected",
)
#: Metrics that are counts (not divided into lakh).
COUNTS = {"Count of Disbursement"}


@dataclass
class Reco:
    months: list[date]
    products: list[str]
    #: (block, row label) -> {month: value in rupees or a count}
    values: dict[tuple[str, str], dict[date, float]] = field(default_factory=dict)
    insurance: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def get(self, block: str, row: str, m: date) -> float | None:
        return self.values.get((block, row), {}).get(m)


def _has(con: duckdb.DuckDBPyConnection, view: str) -> bool:
    try:
        con.execute(f"SELECT 1 FROM {view} LIMIT 1").fetchall()
        return True
    except duckdb.Error:
        return False


def _put(r: Reco, block: str, row: str, rows) -> None:
    d = r.values.setdefault((block, row), {})
    for m, v in rows:
        if m is not None:
            d[m] = float(v or 0)


def build(con: duckdb.DuckDBPyConnection) -> Reco:
    """Summarise the loaded reports by month (portfolio months) and product. POS is
    Standard POS (0 to 90 DPD, not written off), the fee grid's basis."""
    if not _has(con, "v_portfolio"):
        return Reco([], [], missing=["Portfolio file"])
    months = [m for (m,) in con.execute("SELECT month FROM v_months ORDER BY 1").fetchall()]
    products = [
        p
        for (p,) in con.execute(
            "SELECT coalesce(product_type, 'OTHER') FROM v_portfolio GROUP BY 1 "
            "ORDER BY sum(closing_pos) DESC NULLS LAST"
        ).fetchall()
    ]
    r = Reco(months, products)
    pos = con.execute(
        """SELECT month, coalesce(product_type, 'OTHER'),
                  sum(closing_pos) FILTER (WHERE is_standard),
                  sum(closing_pos) FILTER (WHERE coalesce(dpd, 0) > 90
                                             AND NOT coalesce(write_off_flag, FALSE))
           FROM v_portfolio GROUP BY ALL"""
    ).fetchall()
    prev = dict(con.execute("SELECT month, prev_month FROM v_months").fetchall())
    close = {(m, p): c for m, p, c, _ in pos}
    for p in products:
        _put(r, p, "Closing POS", [(m, c) for m, pp, c, _ in pos if pp == p])
        _put(r, p, "Substandard POS", [(m, s) for m, pp, _, s in pos if pp == p])
        _put(
            r,
            p,
            "Opening POS",
            [(m, close.get((prev[m], p))) for m in months if prev.get(m) is not None],
        )
    if _has(con, "v_disb"):
        dis = con.execute(
            """SELECT last_day(disbursement_date), coalesce(product_type, 'OTHER'),
                      sum(disbursement_amount), count(*)
               FROM v_disb WHERE disbursement_date IS NOT NULL GROUP BY ALL"""
        ).fetchall()
        for p in products:
            _put(r, p, "Disbursement Amount", [(m, a) for m, pp, a, _ in dis if pp == p])
            _put(r, p, "Count of Disbursement", [(m, n) for m, pp, _, n in dis if pp == p])
    if _has(con, "silver_charges"):
        fee = con.execute(
            """SELECT last_day(c.charge_date), coalesce(l.product_type, 'OTHER'),
                      sum(coalesce(c.charge_amount, 0) - coalesce(c.waiver_amount, 0)
                          - coalesce(c.refund_amount, 0))
               FROM silver_charges c LEFT JOIN v_loan l USING (lan)
               WHERE c.charge_date IS NOT NULL GROUP BY ALL"""
        ).fetchall()
        for p in products:
            _put(r, p, "Fee Collected", [(m, a) for m, pp, a in fee if pp == p])
    else:
        r.missing.append("LPF and other charges (Fee Collected)")
    if _has(con, "v_coll"):
        own = ", ".join(f"'{x}'" for x in OWN_COLLECTORS)
        agent = f"upper(coalesce(collected_by, '')) NOT IN ({own})"
        for part, col in (("Principal", "principal_collected"), ("Interest", "interest_collected")):
            for label, lo, hi in BUCKETS:
                cond = f"coalesce(dpd_month_start, 0) >= {lo}" + (
                    f" AND coalesce(dpd_month_start, 0) <= {hi}" if hi is not None else ""
                )
                q = f"""SELECT month, sum({col}) FROM v_coll
                        WHERE NOT is_reversed AND {cond} AND NOT ({agent}) GROUP BY 1"""
                _put(r, part, label, con.execute(q).fetchall())
            q = f"""SELECT month, sum({col}) FROM v_coll
                    WHERE NOT is_reversed AND coalesce(dpd_month_start, 0) > 360 AND {agent}
                    GROUP BY 1"""
            _put(r, part, AGENTS_ROW, con.execute(q).fetchall())
    else:
        r.missing.append("Collections file")
    if _has(con, "silver_insurance"):
        ins = con.execute(
            """SELECT last_day(insurance_date), upper(coalesce(insurance_type, 'OTHER')), count(*)
               FROM silver_insurance WHERE insurance_date IS NOT NULL GROUP BY ALL"""
        ).fetchall()
        r.insurance = sorted({t for _, t, _ in ins})
        for t in r.insurance:
            _put(r, "Insurance", t, [(m, n) for m, tt, n in ins if tt == t])
    else:
        r.missing.append("Insurance policies")
    return r


def quarters(months: list[date], fy_start: date) -> list[tuple[str, list[date]]]:
    """The financial-year quarters the months fall in, oldest first, each with its months
    (only months loaded). Label as in the Master Reco: 'Q1 FY 26-27'."""
    out: dict[tuple[int, int], list[date]] = {}
    for m in months:
        k = (m.year - fy_start.year) * 12 + m.month - fy_start.month
        fy, idx = fy_start.year + k // 12, (k % 12) // 3
        out.setdefault((fy, idx), []).append(m)
    return [
        (f"Q{i + 1} FY {str(fy)[2:]}-{str(fy + 1)[2:]}", ms) for (fy, i), ms in sorted(out.items())
    ]
