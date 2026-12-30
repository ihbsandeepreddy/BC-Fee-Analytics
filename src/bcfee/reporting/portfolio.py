"""Queries behind the dashboards: data readiness, the loan book and the BC fee.

Every function takes a DuckDB connection to the engagement catalog (with the check
helper views installed, see :func:`connect`) and returns a pandas DataFrame. They read
Silver only, so PII stays tokenised.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

from bcfee.checks import sql as sqlkit
from bcfee.dictionary import load_dictionary
from bcfee.storage import Engagement, Manifest, refresh_catalog
from bcfee.types import sql_str

DPD_BUCKETS = ("Current", "1-30", "31-60", "61-90", "91-180", "180+")


def connect(e: Engagement | str | Path, refresh: bool = True) -> duckdb.DuckDBPyConnection:
    """A read-only catalog connection with the helper views (``v_portfolio``,
    ``v_fee_compare`` ...)."""
    e = e if isinstance(e, Engagement) else Engagement(Path(e).resolve())
    sqlkit.prepare(e)  # before the catalog is opened: it can take minutes the first time
    if refresh or not e.catalog_path.exists():
        refresh_catalog(e)
    from bcfee import limits
    from bcfee.storage.catalog import connect_file

    con = limits.apply(connect_file(e.catalog_path, read_only=True))
    sqlkit.install(con, e)
    return con


def _df(con: duckdb.DuckDBPyConnection, q: str) -> pd.DataFrame:
    return con.sql(q).df()


def readiness(e: Engagement | str | Path) -> pd.DataFrame:
    """One row per report of the data request (and the fee ledger and control totals):
    received, files, rows, rejects, missing required columns."""
    e = e if isinstance(e, Engagement) else Engagement(Path(e).resolve())
    loads = Manifest.read(e).current_loads()
    rows = []
    for r in load_dictionary().reports:
        mine = [x for x in loads if x.report == r.slug]
        ok = [x for x in mine if x.status == "silver"]
        rows.append(
            {
                "report": r.name,
                "slug": r.slug,
                "received": bool(ok),
                "status": ("Loaded" if ok else ("Needs mapping" if mine else "Not received")),
                "tapes": len({x.as_on_date for x in ok}),
                "latest_tape": max((x.as_on_date for x in ok), default=None),
                "rows": sum(x.rows_silver for x in ok),
                "rejected": sum(x.rows_rejected for x in mine),
                "duplicate_keys": sum(x.duplicate_keys for x in ok),
                "missing_required": ", ".join(
                    sorted({c for x in mine for c in x.missing_required})
                ),
                "warnings": sum(len(x.warnings) for x in mine),
            }
        )
    return pd.DataFrame(rows)


def months(con: duckdb.DuckDBPyConnection) -> list:
    """Portfolio months loaded, oldest first."""
    return [r[0] for r in con.execute("SELECT month FROM v_months ORDER BY month").fetchall()]


def fee_streams() -> dict[str, str]:
    """Fee code to stream name (F1 to F9) from the fee grid."""
    from bcfee.feegrid import stream_names

    return stream_names()


def _inr(v: float) -> str:
    """Rs with Indian digit grouping: Rs 12,34,567.89."""
    whole, _, paise = f"{abs(v):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail, head = f"{head[-2:]},{tail}", head[:-2]
    return f"{'-' if v < 0 else ''}Rs {tail}.{paise}"


def duplicate_note(loans, rows, pos, fee, fee_once) -> str | None:
    """What the exact repeated Portfolio rows do to one row of a fee output, in words; None
    where there are none."""
    diff = round(float(fee or 0) - float(fee_once or 0), 2)
    out = []
    if rows:
        out.append(
            f"{int(loans):,} {'loan is' if loans == 1 else 'loans are'} repeated in the Portfolio "
            f"file as exact copies of the whole row: {int(rows):,} extra "
            f"{'row' if rows == 1 else 'rows'} with {_inr(float(pos or 0))} closing POS, "
            "counted here again."
        )
    elif diff:
        out.append("The previous month's Standard POS counts exact repeated rows again.")
    if out and diff:
        out.append(
            f"With each loan counted once the fee is {_inr(float(fee_once or 0))} "
            f"({_inr(abs(diff))} {'lower' if diff > 0 else 'higher'})."
        )
    elif out:
        out.append("The fee is the same with each loan counted once.")
    return " ".join(out) or None


def _add_duplicates(df: pd.DataFrame, fee: str, once: str) -> pd.DataFrame:
    """``dup_fee`` (the fee on the repeated rows) and ``dup_note`` on a fee table."""
    df["dup_fee"] = (df[fee].fillna(0) - df[once].fillna(0)).round(2)
    hit = (df.dup_rows.fillna(0) > 0) | (df.dup_fee != 0)
    df["dup_note"] = None
    if hit.any():
        d = df[hit]
        df.loc[hit, "dup_note"] = [
            duplicate_note(*x)
            for x in zip(d.dup_loans, d.dup_rows, d.dup_pos, d[fee], d[once], strict=True)
        ]
    return df


def fee_comparison(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Recomputed and booked fee by month and stream (F1 to F9), with the difference
    (booked minus recomputed). Months before the first booking show booked as blank."""
    df = _df(
        con,
        """SELECT fee_month AS month, fee_code,
                  CAST(recomputed_fee AS DOUBLE) AS recomputed,
                  CAST(booked_fee AS DOUBLE) AS booked,
                  CAST(difference AS DOUBLE) AS difference,
                  CAST(recomputed_once AS DOUBLE) AS recomputed_once, dup_loans, dup_rows,
                  CAST(dup_pos AS DOUBLE) AS dup_pos
           FROM v_fee_compare ORDER BY fee_month, fee_code""",
    )
    if not df.empty:
        _add_duplicates(df, "recomputed", "recomputed_once")
        df["stream"] = df.fee_code.map(fee_streams()).fillna(df.fee_code)
    return df


def fee_summary(con: duckdb.DuckDBPyConnection, start=None, end=None) -> pd.DataFrame:
    """Recomputed vs booked fee by stream over the period (months between ``start`` and
    ``end``, default: months with a booking, or every
    month recomputed when no fee ledger is loaded), with the difference and its % of booked."""
    where = []
    if start:
        where.append(f"fee_month >= {sql_str(str(start))}::DATE")
    if end:
        where.append(f"fee_month <= {sql_str(str(end))}::DATE")
    ledger = _df(con, "SELECT count(*) AS n FROM v_fee_booked").n[0] > 0
    if not where and ledger:
        where.append("booked_fee IS NOT NULL")
    where = where or ["TRUE"]
    df = _df(
        con,
        f"""SELECT fee_code, CAST(sum(recomputed_fee) AS DOUBLE) AS recomputed,
                   CAST(coalesce(sum(booked_fee), 0) AS DOUBLE) AS booked,
                   CAST(coalesce(sum(booked_fee), 0) - sum(recomputed_fee) AS DOUBLE) AS difference,
                   count(*) FILTER (WHERE abs(difference) > 1) AS months_with_difference,
                   CAST(sum(recomputed_once) AS DOUBLE) AS recomputed_once,
                   CAST(sum(dup_loans) AS BIGINT) AS dup_loans,
                   CAST(sum(dup_rows) AS BIGINT) AS dup_rows,
                   CAST(sum(dup_pos) AS DOUBLE) AS dup_pos
            FROM v_fee_compare WHERE {" AND ".join(where)} GROUP BY fee_code ORDER BY fee_code""",
    )
    if not df.empty:
        _add_duplicates(df, "recomputed", "recomputed_once")
        if not ledger:  # nothing to compare with: a difference would only be our own figure
            df["booked"] = df["difference"] = None
            df["months_with_difference"] = 0
        df.insert(1, "stream", df.fee_code.map(fee_streams()).fillna(df.fee_code))
        df["difference_pct"] = None
        if ledger:
            share = df.difference / df.booked.where(df.booked != 0) * 100
            df["difference_pct"] = share.round(2)
    return df


def aum_trend(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Average Standard AUM (the F1 / F3 / F7 base) and loans by month and product."""
    return _df(
        con,
        """SELECT month, product_type AS product, CAST(avg_std AS DOUBLE) AS avg_std_aum,
                  CAST(closing_total AS DOUBLE) AS closing_pos, loans
           FROM v_std_aum ORDER BY month, product""",
    )


def dpd_mix(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Principal outstanding (not written off) by month and DPD bucket, with shares."""
    df = _df(
        con,
        """SELECT month,
                  CASE WHEN coalesce(dpd, 0) <= 0 THEN 'Current'
                       WHEN dpd <= 30 THEN '1-30' WHEN dpd <= 60 THEN '31-60'
                       WHEN dpd <= 90 THEN '61-90' WHEN dpd <= 180 THEN '91-180'
                       ELSE '180+' END AS bucket,
                  CAST(sum(closing_pos) AS DOUBLE) AS pos, count(*) AS loans
           FROM v_portfolio
           WHERE coalesce(closing_pos, 0) > 0 AND NOT coalesce(write_off_flag, FALSE)
           GROUP BY ALL""",
    )
    if df.empty:
        return df
    df["share_pct"] = df.pos / df.groupby("month").pos.transform("sum") * 100
    df["order"] = df.bucket.map({b: i for i, b in enumerate(DPD_BUCKETS)})
    return df.sort_values(["month", "order"]).reset_index(drop=True)


#: The columns of the BC fee computation by tranche (branch x disbursement month), as in
#: the client's BC fee working.
TRANCHE_COLUMNS = (
    ("product_type", "Product"),
    ("branch_code", "Branch"),
    ("disb_month", "Disbursement month"),
    ("loans", "Loans"),
    ("disbursed", "Total loan amount"),
    ("opening_std", "Standard POS, previous month"),
    ("closing_std", "Standard POS, this month"),
    ("avg_std", "Average Standard AUM (ANR)"),
    ("gnpa_pos", "GNPA POS on book"),
    ("wo_pos", "Written-off POS"),
    ("pos_90", "90+ DPD POS (incl. written off)"),
    ("dpd90_pct", "90+ DPD % of disbursement"),
    ("base_pct", "Base rate % p.a."),
    ("base_fee", "Base fee"),
    ("perf_pct", "Performance fee % p.a."),
    ("perf_fee", "Performance fee"),
    ("total_fee", "Total BC fee"),
    ("days", "Days"),
)
#: Added when every row is counted: what the exact repeated rows put into the tranche.
DUPLICATE_COLUMNS = (
    ("dup_note", "Duplicate description"),
    ("dup_loans", "Loans repeated"),
    ("dup_rows", "Extra rows"),
    ("dup_pos", "Closing POS of extra rows"),
    ("dup_fee", "Fee on extra rows"),
)


def fee_by_tranche(con: duckdb.DuckDBPyConnection, month=None, once: bool = False) -> pd.DataFrame:
    """The base and performance fee per tranche (one branch's loans disbursed in one month)
    for ``month`` (default: every month), on the tranche's average Standard AUM (opening and
    closing Standard POS; NPA and written-off loans excluded) x days / 365. 90+ DPD % = (GNPA
    POS on book + written-off POS) / the tranche's disbursement. Every row of the Portfolio
    file counts, with :data:`DUPLICATE_COLUMNS` for its exact repeated rows; ``once`` counts
    each loan once instead."""
    if once:
        src = """(SELECT * REPLACE (
            opening_std_once AS opening_std, closing_std_once AS closing_std,
            avg_std_once AS avg_std, gnpa_once AS gnpa_pos, wo_once AS wo_pos,
            gnpa_once + wo_once AS pos_90, dpd90_once AS dpd90_pct, perf_pct_once AS perf_pct,
            base_fee_once AS base_fee, perf_fee_once AS perf_fee,
            base_fee_once + perf_fee_once AS total_fee) FROM v_fee_tranche)"""
        extra = ""
    else:
        src = "v_fee_tranche"
        extra = """, dup_loans, dup_rows, CAST(dup_pos AS DOUBLE) AS dup_pos,
                   CAST(base_fee_once + perf_fee_once AS DOUBLE) AS total_once"""
    where = f"WHERE month = {sql_str(str(month))}::DATE" if month else ""
    df = _df(
        con,
        f"""SELECT month, product_type, branch_code, strftime(tranche, '%Y-%m') AS disb_month,
                   loans, CAST(disbursed AS DOUBLE) AS disbursed,
                   CAST(opening_std AS DOUBLE) AS opening_std,
                   CAST(closing_std AS DOUBLE) AS closing_std,
                   CAST(avg_std AS DOUBLE) AS avg_std, CAST(gnpa_pos AS DOUBLE) AS gnpa_pos,
                   CAST(wo_pos AS DOUBLE) AS wo_pos, CAST(pos_90 AS DOUBLE) AS pos_90,
                   CAST(dpd90_pct AS DOUBLE) AS dpd90_pct, CAST(base_pct AS DOUBLE) AS base_pct,
                   CAST(base_fee AS DOUBLE) AS base_fee,
                   CAST(CASE WHEN product_type IN ('MFI', 'BMS', 'BSS') THEN perf_pct ELSE 0 END
                        AS DOUBLE) AS perf_pct,
                   CAST(perf_fee AS DOUBLE) AS perf_fee, CAST(total_fee AS DOUBLE) AS total_fee,
                   days{extra}
            FROM {src} {where}
            ORDER BY month, product_type, branch_code, tranche""",
    )
    return df if once else _add_duplicates(df, "total_fee", "total_once")


def npa_trend(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """90+ DPD % of principal outstanding (not written off) by month and product: the
    ratio behind the performance fee slabs."""
    return _df(
        con,
        """SELECT month, coalesce(product_type, '(blank)') AS product,
                  CAST(coalesce(sum(closing_pos) FILTER (WHERE dpd > 90), 0) * 100.0
                       / nullif(sum(closing_pos), 0) AS DOUBLE) AS npa_pct
           FROM v_portfolio
           WHERE coalesce(closing_pos, 0) > 0 AND NOT coalesce(write_off_flag, FALSE)
           GROUP BY ALL ORDER BY month, product""",
    )


def collections_90(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Receipts on loans over 90 DPD (the F2 base) by month and collector."""
    return _df(
        con,
        """SELECT month, coalesce(collected_by, '(blank)') AS collected_by,
                  CAST(sum(collection_amount) AS DOUBLE) AS amount, count(*) AS receipts
           FROM v_coll WHERE NOT is_reversed AND dpd_month_start > 90
           GROUP BY ALL ORDER BY month, collected_by""",
    )


def complaint_rate(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Complaints as % of customers by quarter, with the F9 clawback slab and deduction.
    Quarters without a customer base (complaints dated outside the period) are left out;
    DTL-01 reports those."""
    return _df(
        con,
        """SELECT quarter, complaints, customers, complaints_pct, slab,
                  CAST(deduction_pct AS DOUBLE) AS deduction_pct
           FROM v_complaint_rate WHERE customers IS NOT NULL ORDER BY quarter""",
    )


def loan_history(con: duckdb.DuckDBPyConnection, lan: str) -> pd.DataFrame:
    """Every portfolio month of one LAN."""
    return _df(
        con,
        f"""SELECT month, product_type, CAST(closing_pos AS DOUBLE) AS closing_pos, dpd,
                   asset_class, write_off_flag
            FROM v_portfolio WHERE lan = {sql_str(lan)} ORDER BY month""",
    )


def loan_receipts(con: duckdb.DuckDBPyConnection, lan: str) -> pd.DataFrame:
    """Every receipt of one LAN."""
    return _df(
        con,
        f"""SELECT receipt_id, receipt_date, CAST(collection_amount AS DOUBLE) AS amount,
                   dpd_month_start, collection_mode, collected_by, is_reversed, write_off_flag
            FROM v_coll WHERE lan = {sql_str(lan)} ORDER BY receipt_date""",
    )


def loan_profile(con: duckdb.DuckDBPyConnection, lan: str) -> dict:
    """Register terms of one LAN (customer ID only; names stay tokenised)."""
    df = _df(
        con,
        f"""SELECT lan, customer_id, product_type, branch_code, disbursement_date,
                   CAST(disbursement_amount AS DOUBLE) AS disbursement_amount, disbursement_mode,
                   old_lan, in_register
            FROM v_disb WHERE lan = {sql_str(lan)}""",
    )
    return df.iloc[0].to_dict() if len(df) else {}


def loan_dimensions(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """LAN to product and branch, to slice exceptions."""
    return _df(con, "SELECT lan, product_type, branch_code FROM v_disb")


def exceptions_frame(con: duckdb.DuckDBPyConnection, exceptions) -> pd.DataFrame:
    """A run's exceptions (Arrow, dispositions applied) with the LAN, product, branch and
    agent or employee, for slicing. The LAN is the entity for loan-level tests, else
    ``details.lan``; branch, agent and employee come from the details when the test gives them.
    """
    con.register("_x", exceptions)
    try:
        return (
            con.sql(
                """SELECT x.*, l.product_type AS product,
                      coalesce(x.d_branch, l.branch_code,
                               CASE WHEN x.entity_type = 'branch' THEN x.entity_id END) AS branch,
                      coalesce(x.d_agent,
                               CASE WHEN x.entity_type = 'agent' THEN x.entity_id END) AS agent,
                      coalesce(x.d_employee,
                               CASE WHEN x.entity_type = 'employee' THEN x.entity_id END)
                        AS employee
               FROM (SELECT *, CASE WHEN entity_type = 'lan' THEN entity_id
                                    ELSE json_extract_string(details, '$.lan') END AS lan,
                            json_extract_string(details, '$.branch_code') AS d_branch,
                            json_extract_string(details, '$.agent_id') AS d_agent,
                            coalesce(json_extract_string(details, '$.employee_id'),
                                     json_extract_string(details, '$.approver_id')) AS d_employee
                     FROM _x) x
               LEFT JOIN v_disb l USING (lan)"""
            )
            .df()
            .drop(columns=["d_branch", "d_agent", "d_employee"])
        )
    finally:
        con.unregister("_x")
