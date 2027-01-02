"""Analyses behind the Excel analytics workbook, as in Loans Analytics, for the BC book.

All of it runs in DuckDB over the engagement catalog, so it scales with the data:

* :func:`install_profiles` - the terms every LAN-level exception row carries: LAN, customer
  ID, branch, product, disbursement date and amount, and POS, DPD and asset class on the
  latest portfolio month.
* :func:`install_exceptions` / :func:`lan_scores` - the run's exceptions with the LAN each
  belongs to, and a traceable risk score per LAN.
* :func:`control_totals` - each report's records and main amount by month, next to the
  team's control totals from the system (report CT).
* :func:`data_profile` - per report, file and column: filled, missing, distinct, min, max,
  total, negatives and zeros: a bird's-eye view of the data and of its completeness.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import pyarrow as pa

from bcfee.dictionary import load_dictionary
from bcfee.storage import Engagement, Manifest
from bcfee.types import DataType, quote_ident, sql_str

#: Standard column holding each exception's record, by the test's entity type.
ENTITY_COLUMN = {
    "lan": "lan",
    "customer": "customer_id",
    "receipt": "receipt_id",
    "branch": "branch_code",
    "agent": "agent_id",
    "employee": "employee_id",
    "account": "account_number",
    "account_day": "account_number | date",
    "complaint": "complaint_id",
    "charge": "charge_id",
    "policy": "policy_number",
    "ledger_entry": "ledger_entry",
    "stream_month": "fee_code | month",
    "stream_quarter": "fee_code | quarter",
    "stream": "fee_code",
    "quarter": "quarter",
    "segment": "segment",
    "cluster": "cluster",
    "customer_group": "household_id",
    "user": "user",
    "report": "report",
    "column": "column",
    "record": "record",
}

#: Loan terms shown beside every LAN, in this order.
PROFILE_COLUMNS = (
    ("lan", "LAN"),
    ("customer_id", "Unique ID (customer_id)"),
    ("branch_code", "Branch"),
    ("product_type", "Product"),
    ("disbursement_date", "Disbursement Date"),
    ("disbursement_amount", "Disbursement Amount"),
    ("closing_pos", "POS (latest month)"),
    ("dpd", "DPD (latest month)"),
    ("asset_class", "Asset class"),
)

#: Risk points of the LAN score (shown on the How to use sheet).
SCORING = {
    "severity_points": {"High": 10, "Medium": 5, "Low": 2},
    "analytic_points": 3,
    "amount_points_per_lakh": 1,
    "amount_points_cap": 20,
    "npa_points": 10,
    "dpd_points_per_30": 2,
}


def entity_column(entity_type: str | None) -> str:
    return ENTITY_COLUMN.get(entity_type or "", entity_type or "record")


def exception_lan_sql(alias: str = "x") -> str:
    """The LAN an exception belongs to: its entity for loan-level tests, else the ``lan``
    its detail fields name."""
    return (
        f"CASE WHEN {alias}.entity_type = 'lan' THEN {alias}.entity_id "
        f"ELSE json_extract_string({alias}.details, '$.lan') END"
    )


def finding_text(reason: str | None, expected: Any, actual: Any, details: str | None) -> str:
    """One plain sentence for an exception: its reason, else expected against actual."""
    parts: list[str] = []
    if reason:
        r = str(reason).strip().rstrip(".")
        parts.append(r[:1].upper() + r[1:] + ".")
    if expected not in (None, "") or actual not in (None, ""):
        parts.append(
            f"Expected {expected if expected not in (None, '') else '-'}, found "
            f"{actual if actual not in (None, '') else '-'}."
        )
    if not parts and details:
        try:
            d = json.loads(details)
            parts.append("; ".join(f"{k}: {v}" for k, v in d.items() if v is not None)[:300])
        except ValueError:
            pass
    return " ".join(parts)


def install_profiles(con: duckdb.DuckDBPyConnection) -> None:
    """Create ``_profile`` (one row per LAN, :data:`PROFILE_COLUMNS`) on ``con``: the
    disbursement register's terms, with POS, DPD and asset class from the latest month."""
    try:
        # A large book's is already in its cache folder: read from there, not held in memory.
        kept = con.execute(
            "SELECT count(*) FROM duckdb_views() WHERE view_name = 'v_profile' "
            "AND sql LIKE '%read_parquet%'"
        ).fetchall()[0][0]
        kind = "VIEW" if kept else "TABLE"
        con.execute(f"CREATE OR REPLACE TEMP {kind} _profile AS SELECT * FROM v_profile").fetchall()
    except duckdb.Error:  # no portfolio or register loaded
        con.execute(
            """CREATE OR REPLACE TEMP TABLE _profile (lan VARCHAR, customer_id VARCHAR,
               branch_code VARCHAR, product_type VARCHAR, disbursement_date DATE,
               disbursement_amount DECIMAL(18,2), closing_pos DECIMAL(18,2), dpd INTEGER,
               asset_class VARCHAR, npa_flag BOOLEAN)"""
        ).fetchall()


# Each report's record count and main amount by month, as DCI-01 agrees them to the
# control totals file (report CT). (report no, slug, period date, main amount, label)
CT_PARTS: tuple[tuple[str, str, str, str | None, str], ...] = (
    ("1", "portfolio", "month", "closing_pos", "Closing POS (all loans in the file)"),
    ("2", "customer_master", "month", None, "Customers (count only)"),
    ("3", "disbursements", "disbursement_date", "disbursement_amount", "Disbursement amount"),
    ("4", "collections", "receipt_date", "collection_amount", "Collection amount"),
    ("5", "loan_events", "event_date", "event_amount", "Event amount"),
    ("6", "charges", "charge_date", "charge_amount", "Charge amount (before GST)"),
    ("7", "accounts_opened", "account_opening_date", "opening_amount", "Opening amount"),
    ("8", "cash_transactions", "transaction_date", "transaction_amount", "Transaction amount"),
    ("9", "insurance", "insurance_date", None, "Policies (count only)"),
    ("10", "scheme_enrolments", "scheme_date", None, "Enrolments (count only)"),
    ("11", "complaints", "complaint_date", None, "Complaints (count only)"),
)
_CT_VIEW = {"portfolio": "v_portfolio", "customer_master": "v_customer_m"}


def control_totals(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """One row per report and month: records and the report's main amount in the data
    loaded, next to the team's control totals from the system (report CT), with the
    differences. Reports not received are left out."""
    d = load_dictionary()
    parts = []
    for no, slug, date, amt, label in CT_PARTS:
        view = _CT_VIEW.get(slug, f"silver_{slug}")
        month = date if slug in _CT_VIEW else f"last_day({date})"
        q = (
            f"SELECT '{no}' AS no, {sql_str(d.report(slug).name)} AS report, "
            f"{sql_str(label)} AS what, {month} AS month, count(*) AS n, "
            f"{f'sum({amt})' if amt else 'NULL'}::DECIMAL(18,2) AS amt FROM {view} GROUP BY ALL"
        )
        try:
            con.execute(f"SELECT * FROM ({q}) LIMIT 0").fetchall()
        except duckdb.Error:
            continue
        parts.append(q)
    if not parts:
        return pd.DataFrame()
    try:
        con.execute("SELECT 1 FROM silver_control_totals LIMIT 0").fetchall()
        ct = (
            "SELECT report_no AS no, last_day(report_month) AS month, sum(record_count) AS ct_n, "
            "sum(amount_total)::DECIMAL(18,2) AS ct_amt FROM silver_control_totals GROUP BY ALL"
        )
    except duckdb.Error:
        ct = (
            "SELECT NULL::VARCHAR AS no, NULL::DATE AS month, NULL::BIGINT AS ct_n, "
            "NULL::DECIMAL(18,2) AS ct_amt WHERE FALSE"
        )
    rows = con.execute(
        f"""WITH o AS ({" UNION ALL ".join(parts)})
            SELECT o.no, o.report, o.what, o.month, o.n, o.amt, c.ct_n, c.ct_amt,
                   CASE WHEN c.ct_n IS NOT NULL THEN o.n - c.ct_n END,
                   CASE WHEN c.ct_amt IS NOT NULL THEN coalesce(o.amt, 0) - c.ct_amt END
            FROM o LEFT JOIN ({ct}) c ON c.no = o.no AND c.month = o.month
            WHERE o.month IS NOT NULL
            ORDER BY CAST(o.no AS INTEGER), o.month"""
    ).fetchall()
    cols = ["Report no", "Report", "Main amount", "Month", "Records (data)", "Amount (data)",
            "Records (CT)", "Amount (CT)", "Records difference", "Amount difference"]  # fmt: skip
    return pd.DataFrame(rows, columns=cols)


def _profiled(
    e: Engagement, con: duckdb.DuckDBPyConnection, slug: str, recs: list, aggs: str
) -> dict[str, dict]:
    """The figures of each load of one report, by load. Reading every column of a full month
    takes a minute and a loaded file never changes, so they are kept in ``cache/``, named by
    what they are made from: the file, its categories and the figures asked for."""
    from bcfee.categories import saved

    maps = {k: v for k, v in saved(e).items() if k.startswith(slug + ".")}
    folder = e.root / "cache"

    def kept(rec) -> Path:
        text = json.dumps([rec.load_id, rec.silver_path, maps, aggs], sort_keys=True)
        mark = hashlib.sha256(text.encode()).hexdigest()[:16]
        return folder / f"profile-{slug}-{mark}.json"

    files = {r.load_id: kept(r) for r in recs}
    out: dict[str, dict] = {}
    for load_id, path in files.items():
        try:
            out[load_id] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    todo = [x for x in files if x not in out]
    if todo:
        cur = con.execute(
            f"SELECT _load_id, count(*) AS n, {aggs} FROM {quote_ident('silver_' + slug)} "
            f"WHERE _load_id IN ({', '.join(sql_str(x) for x in todo)}) GROUP BY _load_id"
        )
        names = [c[0] for c in cur.description]
        folder.mkdir(exist_ok=True)
        for values in cur.fetchall():
            row = dict(zip(names, values, strict=True))
            out[row["_load_id"]] = row
            part = files[row["_load_id"]].with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
            part.write_text(json.dumps(row), encoding="utf-8")
            part.replace(files[row["_load_id"]])
    now = {p.name for p in files.values()}
    for old in folder.glob(f"profile-{slug}-*.json"):
        if old.name not in now:
            try:
                old.unlink(missing_ok=True)
            except OSError:  # another screen is still reading it
                pass
    return out


def data_profile(e: Engagement, con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Per report, file and standard column: whether the file had it, filled / missing
    counts, missing %, distinct values, min, max, total, negatives and zeros (point 18)."""
    d = load_dictionary()
    loads = Manifest.read(e).current_loads()
    out: list[dict] = []
    by_report: dict[str, list] = {}
    for r in loads:
        if r.status == "silver" and r.silver_path:
            by_report.setdefault(r.report, []).append(r)
    for slug, recs in sorted(by_report.items()):
        spec = d.report(slug)
        cols = [c for c in spec.columns]
        aggs = []
        for i, c in enumerate(cols):
            q = quote_ident(c.name)
            aggs.append(f"count({q}) AS f{i}")
            aggs.append(f"approx_count_distinct({q}) AS d{i}")
            if c.data_type in (DataType.AMOUNT, DataType.INTEGER, DataType.RATE):
                aggs += [
                    f"CAST(min({q}) AS VARCHAR) AS mn{i}",
                    f"CAST(max({q}) AS VARCHAR) AS mx{i}",
                    f"CAST(sum({q}) AS VARCHAR) AS s{i}",
                    f"count(*) FILTER (WHERE {q} < 0) AS ng{i}",
                    f"count(*) FILTER (WHERE {q} = 0) AS z{i}",
                ]
            elif c.data_type is DataType.DATE:
                aggs += [
                    f"CAST(min({q}) AS VARCHAR) AS mn{i}",
                    f"CAST(max({q}) AS VARCHAR) AS mx{i}",
                ]
        try:
            res = _profiled(e, con, slug, recs, ", ".join(aggs))
        except duckdb.Error:
            continue
        for rec in recs:
            row = res.get(rec.load_id)
            if not row:
                continue
            n = int(row["n"])
            mapped = {m.standard for m in rec.mapping if m.standard}
            for i, c in enumerate(cols):
                filled = int(row[f"f{i}"])
                if c.name not in mapped and filled == 0:
                    continue
                out.append(
                    {
                        "Report": spec.name,
                        "File": rec.source_name,
                        "Tape date": rec.as_on_date,
                        "Column (standard)": c.name,
                        "Type": c.data_type.value,
                        "In file": "Yes" if c.name in mapped else "No",
                        "Rows": n,
                        "Filled": filled,
                        "Missing": n - filled,
                        "Missing %": round((n - filled) * 100.0 / n, 2) if n else None,
                        "Distinct (approx.)": int(row[f"d{i}"]),
                        "Min": row.get(f"mn{i}"),
                        "Max": row.get(f"mx{i}"),
                        "Total": row.get(f"s{i}"),
                        "Negatives": row.get(f"ng{i}"),
                        "Zeros": row.get(f"z{i}"),
                    }
                )
    df = pd.DataFrame(out)
    if not df.empty:
        for k in ("Min", "Max", "Total"):
            df[k] = df[k].where(df[k].notna(), None)
    return df


def install_exceptions(con: duckdb.DuckDBPyConnection, exceptions: pa.Table) -> None:
    con.register("_xraw", exceptions)
    con.execute(
        f"""CREATE OR REPLACE TEMP TABLE _x AS
            SELECT row_number() OVER () AS xid, *, {exception_lan_sql("_xraw")} AS lan_key,
                   CASE WHEN entity_type = 'customer' THEN entity_id
                        ELSE json_extract_string(details, '$.customer_id') END AS cust_key
            FROM _xraw"""
    ).fetchall()
    con.unregister("_xraw")


#: Loans or customers scored at a time. Each needs its own lists of tests, which DuckDB holds
#: in memory until the query ends: a run with lakhs of exceptions is scored in parts.
SCORE_PART = 200_000


def _score_in_parts(con: duckdb.DuckDBPyConnection, table: str, key: str, sql: str) -> None:
    """Fill ``table`` from ``sql``, whose ``{part}`` is a condition on ``key`` (of ``_xs``)."""
    n = con.execute(f"SELECT approx_count_distinct({key}) FROM _xs").fetchall()[0][0]
    parts = n // SCORE_PART + 1
    for i in range(parts):
        part = f"{key} IS NOT NULL" + (f" AND hash({key}) % {parts} = {i}" if parts > 1 else "")
        what = f"INSERT INTO {table}" if i else f"CREATE OR REPLACE TEMP TABLE {table} AS"
        con.execute(f"{what} {sql.replace('{part}', part)}").fetchall()


def lan_scores(con: duckdb.DuckDBPyConnection, scoring: dict | None = None) -> None:
    """Create ``_lan_risk``: one row per LAN flagged, with its terms and score components.

    Score = severity points of its exceptions + points per distinct test flagged + amount at
    risk (points per lakh, capped) + NPA points + DPD points (per 30 days). Every component
    is a column, so the score is traceable.
    """
    sc = scoring or SCORING
    sp = sc["severity_points"]
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _xs AS "
        "SELECT lan_key, severity, check_ref, amount_at_risk FROM _x WHERE lan_key IS NOT NULL"
    ).fetchall()
    _score_in_parts(
        con,
        "_lan_risk",
        "lan_key",
        f"""WITH x AS (
          SELECT lan_key AS lan,
                 count(*) AS exceptions,
                 count(*) FILTER (WHERE severity = 'High') AS high,
                 count(*) FILTER (WHERE severity = 'Medium') AS medium,
                 count(*) FILTER (WHERE severity = 'Low') AS low,
                 count(DISTINCT check_ref) AS analytics,
                 string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS refs,
                 coalesce(sum(amount_at_risk), 0) AS amount_at_risk
          FROM _xs WHERE {{part}} GROUP BY lan_key)
        SELECT x.lan, p.* EXCLUDE (lan), x.exceptions, x.high, x.medium, x.low, x.analytics,
               x.refs, x.amount_at_risk,
               x.high * {float(sp["High"])} + x.medium * {float(sp["Medium"])}
                 + x.low * {float(sp["Low"])} AS pts_severity,
               x.analytics * {float(sc["analytic_points"])} AS pts_analytics,
               least({float(sc["amount_points_cap"])},
                     x.amount_at_risk / 100000.0 * {float(sc["amount_points_per_lakh"])})
                 AS pts_amount,
               CASE WHEN coalesce(p.npa_flag, FALSE) THEN {float(sc["npa_points"])} ELSE 0 END
                 AS pts_npa,
               floor(greatest(coalesce(p.dpd, 0), 0) / 30.0)
                 * {float(sc["dpd_points_per_30"])} AS pts_dpd
        FROM x LEFT JOIN _profile p USING (lan)""",
    )
    con.execute(
        """CREATE OR REPLACE TEMP TABLE _lan_risk AS
           SELECT *, round(pts_severity + pts_analytics + pts_amount + pts_npa + pts_dpd, 1)
                     AS risk_score,
                  CASE WHEN high > 0 OR coalesce(npa_flag, FALSE) THEN 'High'
                       WHEN exceptions > 0 OR coalesce(dpd, 0) > 30 THEN 'Medium'
                       ELSE 'Low' END AS risk_rating
           FROM _lan_risk"""
    ).fetchall()


def customer_scores(con: duckdb.DuckDBPyConnection, scoring: dict | None = None) -> None:
    """Create ``_cust_risk``: one row per customer with an exception (on the customer or on
    any of their loans), scored like a LAN: severity points + points per distinct test +
    amount at risk (per lakh, capped) + NPA points + DPD points on the worst loan."""
    sc = scoring or SCORING
    sp = sc["severity_points"]
    con.execute(
        """CREATE OR REPLACE TEMP TABLE _xs AS
           SELECT coalesce(x.cust_key, p.customer_id) AS customer_id, x.lan_key, x.severity,
                  x.check_ref, x.amount_at_risk
           FROM _x x LEFT JOIN _profile p ON p.lan = x.lan_key"""
    ).fetchall()
    _score_in_parts(
        con,
        "_cust_risk",
        "customer_id",
        f"""WITH c AS (
          SELECT customer_id,
                 count(*) AS exceptions,
                 count(*) FILTER (WHERE severity = 'High') AS high,
                 count(*) FILTER (WHERE severity = 'Medium') AS medium,
                 count(*) FILTER (WHERE severity = 'Low') AS low,
                 count(DISTINCT check_ref) AS analytics,
                 string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS refs,
                 count(DISTINCT lan_key) AS lans_flagged,
                 coalesce(sum(amount_at_risk), 0) AS amount_at_risk
          FROM _xs WHERE {{part}} GROUP BY customer_id),
        l AS (
          SELECT customer_id, count(*) AS loans,
                 mode(branch_code ORDER BY branch_code) AS branch_code,
                 string_agg(DISTINCT product_type, ', ' ORDER BY product_type) AS products,
                 sum(closing_pos) AS closing_pos, max(dpd) AS dpd,
                 bool_or(coalesce(npa_flag, FALSE)) AS npa_flag
          FROM _profile WHERE customer_id IN (SELECT customer_id FROM c)
          GROUP BY customer_id)
        SELECT c.*, l.loans, l.branch_code, l.products, l.closing_pos, l.dpd, l.npa_flag,
               c.high * {float(sp["High"])} + c.medium * {float(sp["Medium"])}
                 + c.low * {float(sp["Low"])} AS pts_severity,
               c.analytics * {float(sc["analytic_points"])} AS pts_analytics,
               least({float(sc["amount_points_cap"])},
                     c.amount_at_risk / 100000.0 * {float(sc["amount_points_per_lakh"])})
                 AS pts_amount,
               CASE WHEN coalesce(l.npa_flag, FALSE) THEN {float(sc["npa_points"])} ELSE 0 END
                 AS pts_npa,
               floor(greatest(coalesce(l.dpd, 0), 0) / 30.0)
                 * {float(sc["dpd_points_per_30"])} AS pts_dpd
        FROM c LEFT JOIN l USING (customer_id)""",
    )
    con.execute("DROP TABLE _xs").fetchall()
    con.execute(
        """CREATE OR REPLACE TEMP TABLE _cust_risk AS
           SELECT *, round(pts_severity + pts_analytics + pts_amount + pts_npa + pts_dpd, 1)
                     AS risk_score,
                  CASE WHEN high > 0 OR coalesce(npa_flag, FALSE) THEN 'High'
                       WHEN exceptions > 0 OR coalesce(dpd, 0) > 30 THEN 'Medium'
                       ELSE 'Low' END AS risk_rating
           FROM _cust_risk"""
    ).fetchall()


#: Types of Analytics left out of the "one sample from every test" rule: they test the
#: data's completeness, not a loan or a customer.
COMPLETENESS_PREFIXES = ("DCI-", "CRC-")


def pick_samples(
    con: duckdb.DuckDBPyConnection, table: str, key: str, count: int
) -> list[dict[str, Any]]:
    """The high-risk sample from ``table`` (``_lan_risk`` keyed by ``lan`` or
    ``_cust_risk`` keyed by ``customer_id``): first the highest-scored record of every test
    with exceptions (completeness tests aside), so each exception type is represented; then
    the highest scores, preferring branches not yet in the sample, up to ``count``. Each
    row carries ``basis``, why it was picked."""
    if count <= 0:
        return []
    # The rows the choice below can reach: the best of each test, of each branch, and the top.
    best = f"ORDER BY risk_score DESC, {key}"
    wanted = f"""
        SELECT {key} FROM (SELECT {key}, risk_score, unnest(string_split(refs, ', ')) AS ref
                           FROM {table}) QUALIFY row_number() OVER (PARTITION BY ref {best}) = 1
        UNION SELECT {key} FROM {table}
              QUALIFY row_number() OVER (PARTITION BY branch_code {best}) <= 2
        UNION SELECT {key} FROM (SELECT {key} FROM {table} {best} LIMIT {int(count) * 4 + 500})"""
    rows = [
        dict(zip([d[0] for d in cur.description], r, strict=True))
        for cur in [
            con.execute(f"""SELECT * FROM (SELECT *, row_number() OVER ({best}) AS _rank
                                                  FROM {table})
                                    WHERE {key} IN ({wanted}) ORDER BY _rank""")
        ]
        for r in cur.fetchall()
    ]
    if not rows:
        return []
    refs = sorted(
        {
            ref.strip()
            for r in rows
            for ref in str(r.get("refs") or "").split(",")
            if ref.strip() and not ref.strip().startswith(COMPLETENESS_PREFIXES)
        }
    )
    picked: dict[Any, dict] = {}
    for ref in refs:
        if any(ref in str(p.get("refs") or "").split(", ") for p in picked.values()):
            continue
        for r in rows:  # highest score first
            if ref in str(r.get("refs") or "").split(", "):
                picked.setdefault(r[key], dict(r, basis=f"Covers {ref} (highest risk score)"))
                break
    branches = {p.get("branch_code") for p in picked.values()}
    rest = [r for r in rows if r[key] not in picked]
    rest.sort(key=lambda r: (r.get("branch_code") in branches, -float(r["risk_score"] or 0)))
    for r in rest:
        if len(picked) >= count:
            break
        new_branch = r.get("branch_code") not in branches
        picked[r[key]] = dict(
            r,
            basis=f"Risk score rank {r['_rank']}"
            + (", new branch in the sample" if new_branch else ""),
        )
        branches.add(r.get("branch_code"))
    out = sorted(picked.values(), key=lambda r: -float(r["risk_score"] or 0))
    for r in out:
        del r["_rank"]
    return out
