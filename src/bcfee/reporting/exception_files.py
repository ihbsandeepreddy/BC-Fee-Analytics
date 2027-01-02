"""The exception files: every test's exceptions with the client records behind them.

Written as CSV beside the analytics workbook (``<workbook>_csv/``), in four folders:

* ``1 By report/`` - one file per client report for the tests that read only that report
  and flag its records (a receipt, an account, a loan ...): each exception with the full
  record it flagged, every standard column of that report.
* ``2 By test/`` - one file per test that reads several reports or flags a group (a branch,
  an agent, a month): its exceptions with every detail the test produced, and the linked
  record (or loan) where there is one.
* ``3 Duplicates/`` - DCI-02, one file per report: every copy of every duplicate, by
  severity.
* ``4 Reconciliations/`` - CRC-01, one file per reconciliation (for example Disbursement
  register LANs not in the Portfolio file), with each orphan record.

Every row starts with the same identifying columns where the record has them: account
number (LAN or account), the date that places the record in the period, customer name,
customer ID, branch, product and agent. Customer names are read from the Customer Master
as received (the loaded data keeps them as tokens).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

import duckdb

from bcfee.dictionary import Dictionary, load_dictionary
from bcfee.reporting.results import fit
from bcfee.storage import Engagement, Manifest
from bcfee.types import quote_ident, sql_str

#: The date that places a record of each report in the period.
PERIOD_DATE = {
    "portfolio": "report_month",
    "customer_master": "customer_creation_date",
    "disbursements": "disbursement_date",
    "collections": "receipt_date",
    "loan_events": "event_date",
    "charges": "charge_date",
    "accounts_opened": "account_opening_date",
    "cash_transactions": "transaction_date",
    "insurance": "insurance_date",
    "scheme_enrolments": "scheme_date",
    "complaints": "complaint_date",
    "fee_ledger": "fee_month",
    "control_totals": "report_month",
}
#: Entity types that are one client record (or a few); the rest are groups.
RECORD_KEYS = {
    "lan": "lan",
    "receipt": "receipt_id",
    "account": "account_number_masked",
    "policy": "policy_number",
    "complaint": "complaint_id",
    "customer": "customer_id",
}
#: Most records linked to one exception (an account with thousands of transactions is
#: summarised by its test, not listed).
MAX_LINKED = 200

_EXC_COLS = [
    ("x.check_ref", "Analytics Code"),
    ("c.title", "Subheader"),
    ("c.grp", "Type of Analytics"),
    (
        "concat_ws(' ', CASE WHEN json_extract_string(x.details, '$.reason') IS NOT NULL THEN "
        "upper(left(trim(json_extract_string(x.details, '$.reason')), 1)) || "
        "rtrim(substr(trim(json_extract_string(x.details, '$.reason')), 2), '.') || '.' END, "
        "CASE WHEN x.expected IS NOT NULL OR x.actual IS NOT NULL THEN 'Expected ' || "
        "coalesce(x.expected, '-') || ', found ' || coalesce(x.actual, '-') || '.' END)",
        "What was found",
    ),
    ("x.severity", "Severity"),
    ("x.amount_at_risk", "Amount at risk"),
    ("x.expected", "Expected"),
    ("x.actual", "Actual"),
    ("x.difference", "Difference"),
    ("x.as_on_date", "As on"),
    ("x.entity_type", "Flagged item"),
    ("x.entity_id", "Flagged item key"),
    ("coalesce(x.status, 'Open')", "Disposition"),
    ("x.reviewer", "Reviewer"),
    ("x.comment", "Comment"),
]


@dataclass
class OutFile:
    folder: str
    name: str
    what: str
    refs: list[str]
    rows: int
    high: int
    path: Path


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _.&()+-]+", "-", text).strip(" -")[:120]


def _has(con: duckdb.DuckDBPyConnection, view: str) -> bool:
    try:
        con.execute(f"SELECT 1 FROM {view} LIMIT 0").fetchall()
        return True
    except duckdb.Error:
        return False


def install_names(con: duckdb.DuckDBPyConnection, e: Engagement) -> None:
    """``_names(customer_id, customer_name)``: names as received in the Customer Master
    (the loaded data keeps a token), from each current load's own file."""
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _names (customer_id VARCHAR, customer_name VARCHAR)"
    ).fetchall()
    for r in Manifest.read(e).current_loads("customer_master"):
        src = {m.standard: m.source for m in r.mapping if m.standard}
        if not r.bronze_path or "customer_id" not in src or "customer_name" not in src:
            continue
        path = e.absolute(r.bronze_path)
        try:
            con.execute(
                f"""INSERT INTO _names
                    SELECT upper(trim(CAST({quote_ident(src["customer_id"])} AS VARCHAR))),
                           any_value(trim(CAST({quote_ident(src["customer_name"])} AS VARCHAR)))
                    FROM read_parquet({sql_str(str(path))})
                    WHERE {quote_ident(src["customer_id"])} IS NOT NULL GROUP BY 1"""
            ).fetchall()
        except duckdb.Error:
            continue
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _names AS SELECT customer_id, any_value(customer_name) "
        "AS customer_name FROM _names GROUP BY 1"
    ).fetchall()


def _record_select(con, d: Dictionary, slug: str) -> tuple[str, list[str]] | None:
    """SQL for the staged records (:func:`_stage`) of a report with the identifying columns
    first, and the list of output column names."""
    view = f"silver_{slug}"
    if not _has(con, view):
        return None
    rep = d.report(slug)
    names = {c.name for c in rep.columns}
    pii = {c.name for c in rep.columns if c.pii}
    acct = (
        "lan" if "lan" in names else "account_number_masked" if "account_number_masked" in names
        else None
    )  # fmt: skip
    pdate = PERIOD_DATE.get(slug)
    lead: list[tuple[str, str]] = []
    if acct:
        lead.append((f"r.{acct}", "Account number" if acct != "lan" else "LAN"))
    if pdate in names:
        lead.append((f"r.{pdate}", f"Period date ({pdate})"))
    cust = "customer_id" in names
    # Accounts without a customer ID (cash transactions): the account's opening record.
    via_acct = (
        not cust and "lan" not in names and acct == "account_number_masked"
        and slug != "accounts_opened" and _has(con, "silver_accounts_opened")
    )  # fmt: skip
    other = "ao" if via_acct else "p"
    lead.append(("n.customer_name" if cust else "pn.customer_name", "Customer name"))
    lead.append(("r.customer_id" if cust else f"{other}.customer_id", "Customer ID"))
    for col, label in (
        ("branch_code", "Branch"),
        ("product_type", "Product"),
        ("agent_id", "Agent"),
    ):
        if col in names:
            lead.append((f"r.{col}", label))
        elif col == "branch_code" or (col == "product_type" and not via_acct):
            lead.append((f"{other}.{col}", label))
    used = {acct, pdate, "customer_id", "branch_code", "product_type", "agent_id"}
    rest = [c.name for c in rep.columns if c.name not in used and c.name not in pii]
    cols = [f"{e} AS {quote_ident(lbl)}" for e, lbl in lead] + [
        f"r.{quote_ident(c)} AS {quote_ident(c)}" for c in rest
    ]
    cols += ['r._source_file AS "Source file"', 'r._row_no AS "Source row"']
    prof = (
        "LEFT JOIN _pprof p ON p.lan = r.lan LEFT JOIN _pnames pn ON pn.customer_id = p.customer_id"
        if "lan" in names
        else "LEFT JOIN (SELECT account_number_masked, any_value(customer_id) AS customer_id, "
        "any_value(branch_code) AS branch_code FROM silver_accounts_opened GROUP BY 1) ao "
        "ON ao.account_number_masked = r.account_number_masked "
        "LEFT JOIN _pnames pn ON pn.customer_id = ao.customer_id"
        if via_acct
        else "LEFT JOIN (SELECT NULL::VARCHAR AS lan, NULL::VARCHAR AS customer_id, "
        "NULL::VARCHAR AS branch_code, NULL::VARCHAR AS product_type) p ON FALSE "
        "LEFT JOIN _pnames pn ON FALSE"
    )
    sql = (
        f"SELECT r._load_id AS _lid, r._row_no AS _rno, {', '.join(cols)} FROM _prec r "
        f"{'LEFT JOIN _pnames n ON n.customer_id = r.customer_id ' if cust else ''}{prof}"
    )
    return sql, [lbl for _, lbl in lead] + rest + ["Source file", "Source row"]


def install_links(con, d: Dictionary, report_of: dict[str, str]) -> None:
    """``_xlink(xid, report, _lid, _rno)``: the client records behind each record-level
    exception. ``report_of`` gives a test's single report where the exception does not
    name one."""
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _xlink (xid BIGINT, report VARCHAR, _lid VARCHAR, "
        "_rno BIGINT)"
    ).fetchall()
    rep_case = " ".join(f"WHEN {sql_str(k)} THEN {sql_str(v)}" for k, v in report_of.items())
    con.execute(
        f"""CREATE OR REPLACE TEMP VIEW _xr AS
            SELECT xid, entity_type, check_ref,
                   coalesce(split_part(source_report, ' ', 1),
                            CASE check_ref {rep_case or "WHEN '' THEN NULL"} END) AS report,
                   entity_id, source_load_id, source_row_no FROM _x"""
    ).fetchall()
    for rep in d.reports:
        slug = rep.slug
        view = f"silver_{slug}"
        if not _has(con, view):
            continue
        names = {c.name for c in rep.columns}
        types = {
            t
            for (t,) in con.execute(
                f"SELECT DISTINCT entity_type FROM _xr WHERE report = '{slug}'"
            ).fetchall()
        }
        if not types:
            continue
        # How an exception finds its rows: (which exceptions, their value, the row's value).
        # Each is a join of its own, matched by equality: one join on "this OR that" would
        # compare every exception with every row, which never ends on crores of loans.
        ways = []
        # The flagged key is one of the report's columns (after a 'report|' prefix).
        k = f"regexp_replace(x.entity_id, '^{slug}( \\([a-z ]+\\))?\\|', '')"
        for et, col in RECORD_KEYS.items():
            if col in names:
                ways.append((et, k, f"CAST(r.{col} AS VARCHAR)"))
                if et == "customer" and slug == "portfolio":  # 'same_day|C1|2026-05-04'
                    part = "split_part(x.entity_id, '|', 2)"
                    ways.append((et, part, "r.customer_id"))
                if et == "complaint":
                    bare = f"regexp_replace({k}, '^[A-Z_]+\\|', '')"
                    ways.append((et, bare, "CAST(r.complaint_id AS VARCHAR)"))
        if slug == "cash_transactions":
            row = (
                "r.account_number_masked || '|' || CAST(r.transaction_date AS VARCHAR) || '|' "
                "|| r.transaction_type"
            )
            ways.append(("account_day", "x.entity_id", row))
        if slug == "charges":
            row = "r.lan || '|' || r.charge_type || '|' || CAST(r.charge_date AS VARCHAR)"
            ways.append(("charge", "x.entity_id", row))
        keys = [c for c in rep.key_columns if c in names]
        if keys:
            kexpr = " || '|' || ".join(f"CAST(r.{c} AS VARCHAR)" for c in keys)
            if slug == "portfolio":
                month = "last_day(coalesce(r.report_month, r._tape_date))"
                kexpr = f"r.lan || '|' || CAST({month} AS VARCHAR)"
            ident = keys[-1] if slug in ("customer_master", "complaints") else keys[0]
            ways.append(("record", k, kexpr))
            ways.append(
                ("record", f"unnest(string_split({k}, ','))", f"CAST(r.{ident} AS VARCHAR)")
            )
        found = "SELECT x.xid, x.entity_type, r._load_id AS _lid, r._row_no AS _rno, "
        dated = slug in ("portfolio", "customer_master")
        found += f"{'coalesce(r.report_month, r._tape_date)' if dated else 'NULL'} AS _on"
        joins = [
            # The exception names its row.
            f"{found} FROM _xr x JOIN {view} r ON x.source_load_id = r._load_id "
            f"AND x.source_row_no = r._row_no WHERE x.report = '{slug}'"
        ]
        joins += [
            f"{found} FROM (SELECT x.xid, x.entity_type, {mine} AS _k FROM _xr x "
            f"WHERE x.report = '{slug}' AND x.entity_type = '{et}') x "
            f"JOIN {view} r ON x._k = {row}"
            for et, mine, row in ways
            if et in types
        ]
        # Portfolio rows: the month of the exception, else the latest month of the loan.
        pf = (
            " QUALIFY x.entity_type <> 'lan' OR row_number() OVER (PARTITION BY x.xid ORDER BY "
            "(last_day(x._on) = last_day(xx.as_on_date)) DESC, x._on DESC) = 1"
            if slug == "portfolio"
            else " QUALIFY row_number() OVER (PARTITION BY x.xid ORDER BY x._on DESC) = 1"
            if slug == "customer_master"
            else ""
        )
        con.execute(
            f"""INSERT INTO _xlink
                SELECT xid, '{slug}', _lid, _rno FROM (
                  SELECT x.xid, x._lid, x._rno,
                         row_number() OVER (PARTITION BY x.xid ORDER BY x._rno) AS _n
                  FROM ({" UNION ".join(joins)}) x JOIN _x xx ON xx.xid = x.xid
                  {pf})
                WHERE _n <= {MAX_LINKED}"""
        ).fetchall()


def _details(con, where: str) -> list[str]:
    return [
        r[0]
        for r in con.execute(
            f"""SELECT k FROM (SELECT DISTINCT unnest(json_keys(details)) AS k FROM _x x
                WHERE {where} AND details IS NOT NULL) WHERE k NOT IN ('reason') ORDER BY k"""
        ).fetchall()
    ][:60]


#: Exceptions written at a time: each is joined to its record, every column of it, and sorted,
#: which for lakhs of rows at once does not fit in DuckDB's memory.
COPY_ROWS = 200_000


def _stage(con, where: str, slug: str | None) -> None:
    """Small tables with only what the exceptions ``where`` selects need: themselves
    (``_px``), their records (``_prec``), loans (``_pprof``) and customers (``_pnames``).
    Joining the whole book to them instead would hold crores of loans in memory."""
    con.execute(f"CREATE OR REPLACE TEMP TABLE _px AS SELECT * FROM _x x WHERE {where}").fetchall()
    lans, custs = "SELECT lan_key AS lan FROM _px", "SELECT cust_key AS customer_id FROM _px"
    if slug:
        con.execute(
            f"CREATE OR REPLACE TEMP TABLE _prec AS SELECT r.* FROM silver_{slug} r SEMI JOIN "
            "(SELECT l._lid, l._rno FROM _xlink l JOIN _px x USING (xid) "
            f"WHERE report = '{slug}') k ON k._lid = r._load_id AND k._rno = r._row_no"
        ).fetchall()
        have = {c[0] for c in con.execute("DESCRIBE _prec").fetchall()}
        lans += " UNION SELECT lan FROM _prec" if "lan" in have else ""
        custs += " UNION SELECT customer_id FROM _prec" if "customer_id" in have else ""
    con.execute(
        f"CREATE OR REPLACE TEMP TABLE _pprof AS SELECT p.* FROM _profile p SEMI JOIN ({lans}) k "
        "ON k.lan = p.lan"
    ).fetchall()
    if _has(con, "silver_accounts_opened"):
        custs += " UNION SELECT customer_id FROM silver_accounts_opened"
    con.execute(
        "CREATE OR REPLACE TEMP TABLE _pnames AS SELECT n.* FROM _names n SEMI JOIN "
        f"({custs} UNION SELECT customer_id FROM _pprof) k ON k.customer_id = n.customer_id"
    ).fetchall()


def _copy(
    con, sql: str, path: Path, where: str, slug: str | None = None, progress=lambda part: None
) -> int:
    """Write ``sql`` (over the tables of :func:`_stage`) for the exceptions ``where`` selects,
    in the order of ``xid``; returns the rows written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ends = [
        r[0]
        for r in con.execute(
            f"SELECT xid FROM (SELECT x.xid, row_number() OVER (ORDER BY x.xid) AS n FROM _x x "
            f"WHERE {where}) WHERE n % {COPY_ROWS} = 0 ORDER BY xid"
        ).fetchall()
    ]
    part, rows = path.with_name(path.name + ".part"), 0
    try:
        with path.open("wb") as out:
            out.write(b"\xef\xbb\xbf")  # Excel opens UTF-8 CSV correctly only with this mark
            for i, (a, b) in enumerate(zip([0, *ends], [*ends, 1 << 62], strict=True)):
                _stage(con, f"({where}) AND x.xid > {a} AND x.xid <= {b}", slug)
                rows += con.execute(
                    f"COPY ({sql}) TO {sql_str(str(part))} "
                    f"(FORMAT csv, HEADER {'false' if i else 'true'})"
                ).fetchall()[0][0]
                with part.open("rb") as f:
                    shutil.copyfileobj(f, out, 1 << 20)
                progress((i + 1) / (len(ends) + 1))
    finally:
        part.unlink(missing_ok=True)
    return rows


def write_files(
    con: duckdb.DuckDBPyConnection,
    e: Engagement,
    rows: list[dict],
    out_dir: Path,
    required: dict[str, list[str]],
    progress=lambda part: None,
) -> list[OutFile]:
    """Write the exception files; return one entry per file for the workbook's index.
    ``rows``: the run's check table (ref, title, group); ``required``: each test's reports.
    ``_x`` (the run's exceptions), ``_checks`` and ``_profile`` must exist."""
    d = load_dictionary()
    old = "EXCLUDE (xid)" if "xid" in [c[0] for c in con.execute("DESCRIBE _x").fetchall()] else ""
    con.execute(  # numbered in the order of the files: High severity first
        "CREATE OR REPLACE TEMP TABLE _x AS SELECT row_number() OVER (ORDER BY CASE severity "
        f"WHEN 'High' THEN 0 WHEN 'Medium' THEN 1 ELSE 2 END, rowid) AS xid, * {old} FROM _x"
    ).fetchall()
    install_names(con, e)
    single = {ref: reps[0] for ref, reps in required.items() if len(reps) == 1}
    install_links(con, d, single)
    rec_sql = {r.slug: _record_select(con, d, r.slug) for r in d.reports}
    exc_cols = ", ".join(f"{a} AS {quote_ident(b)}" for a, b in _EXC_COLS)
    base = "FROM _px x LEFT JOIN _checks c ON c.ref = x.check_ref"
    order = "ORDER BY x.xid"
    out: list[OutFile] = []
    title = {r["ref"]: r["title"] for r in rows}
    with_exc = [r[0] for r in con.execute("SELECT DISTINCT check_ref FROM _x").fetchall()]

    listed = {"all": con.execute("SELECT count(*) FROM _x").fetchall()[0][0] or 1, "done": 0}

    def write(q: str, path: Path, where: str, slug: str | None = None) -> int:
        n = con.execute(f"SELECT count(*) FROM _x x WHERE {where}").fetchall()[0][0]
        before = listed["done"]
        listed["done"] += n
        return _copy(
            con, q, path, where, slug, lambda part: progress((before + n * part) / listed["all"])
        )

    def record_file(folder, name, what, refs, where, slug, extra_cols=""):
        rs = rec_sql.get(slug)
        if rs is None:
            return
        sql, _ = rs
        q = f"""SELECT {exc_cols}{extra_cols}, rec.* EXCLUDE (_lid, _rno)
                {base}
                LEFT JOIN _xlink l ON l.xid = x.xid AND l.report = '{slug}'
                LEFT JOIN ({sql}) rec ON rec._lid = l._lid AND rec._rno = l._rno
                {order}"""
        path = fit(out_dir / folder, _slug(name))
        n = write(q, path, where, slug)
        high = con.execute(
            f"SELECT count(*) FROM _x x WHERE {where} AND severity = 'High'"
        ).fetchall()[0][0]
        out.append(OutFile(folder, name, what, refs, n, high, path))

    # 3. Duplicates (DCI-02): one file per report.
    if "DCI-02" in with_exc:
        reps = [
            r[0]
            for r in con.execute(
                "SELECT DISTINCT split_part(source_report, ' ', 1) FROM _x "
                "WHERE check_ref = 'DCI-02' ORDER BY 1"
            ).fetchall()
        ]
        con.execute(
            "CREATE OR REPLACE TEMP TABLE _dup AS SELECT 'portfolio|' || lan || '|' || "
            "CAST(month AS VARCHAR) AS k, count(*) AS n, sum(closing_pos) AS pos FROM v_extra "
            "GROUP BY 1"
            if _has(con, "v_extra")
            else "CREATE OR REPLACE TEMP TABLE _dup (k VARCHAR, n BIGINT, pos DECIMAL(18,2))"
        ).fetchall()
        for slug in reps:
            nm = d.report(slug).name if slug in {r.slug for r in d.reports} else slug
            where = f"x.check_ref = 'DCI-02' AND split_part(x.source_report, ' ', 1) = '{slug}'"
            extra = (
                ", CASE WHEN x.entity_id LIKE '%(near duplicate)%' THEN 'Near duplicate "
                "(same loan/account, amount and date)' ELSE 'Same key' END "
                'AS "Duplicate type", TRY_CAST(TRY_CAST(x.actual AS DOUBLE) AS BIGINT) '
                'AS "Times in the file"'
            )
            if slug == "portfolio":  # what each repeat is, and what it adds to the fee base
                n = "(SELECT n FROM _dup WHERE k = x.entity_id)"
                extra += (
                    f", CASE WHEN {n} = TRY_CAST(x.actual AS DOUBLE) - 1 THEN "
                    f"'Exact copies of the whole row: ' || {n} || ' extra' "
                    f"WHEN {n} > 0 THEN {n} || ' exact extra copies; other rows of "
                    "the loan differ' ELSE 'Same loan and month, but the rows differ' END "
                    f'AS "Duplicate description", coalesce({n}, 0) AS "Extra rows (exact copies)", '
                    "coalesce((SELECT pos FROM _dup WHERE k = x.entity_id), 0) "
                    'AS "Closing POS of extra rows", CASE WHEN EXISTS (SELECT 1 FROM v_extra e '
                    "WHERE e._load_id = l._lid AND e._row_no = l._rno) THEN 'Extra copy' "
                    "ELSE 'Counted once' END AS \"In 'each loan once'\""
                )
            record_file("3 Duplicates", f"DCI-02 Duplicates - {nm}",
                        f"Every copy of the duplicates in the {nm}, High severity first.",
                        ["DCI-02"], where, slug, extra)  # fmt: skip
    # 4. Reconciliations (CRC-01): one file per report and key.
    if "CRC-01" in with_exc:
        pairs = con.execute(
            "SELECT DISTINCT split_part(source_report, ' ', 1), entity_type FROM _x "
            "WHERE check_ref = 'CRC-01' ORDER BY 2, 1"
        ).fetchall()
        for i, (slug, et) in enumerate(pairs, 1):
            nm = d.report(slug).name
            target = "Portfolio file" if et == "lan" else "Customer Master"
            key = "LANs" if et == "lan" else "customers"
            where = (f"x.check_ref = 'CRC-01' AND split_part(x.source_report, ' ', 1) = '{slug}' "
                     f"AND x.entity_type = '{et}'")  # fmt: skip
            record_file("4 Reconciliations", f"CRC-01.{i} {nm} {key} not in the {target}",
                        f"Records of the {nm} whose {key[:-1] if key != 'LANs' else 'LAN'} is "
                        f"not in the {target}.", ["CRC-01"], where, slug)  # fmt: skip
    # 1. By report: tests that read one report and flag its records.
    by_rep: dict[str, list[str]] = {}
    for ref in with_exc:
        if ref in ("DCI-02", "CRC-01"):
            continue
        reps = required.get(ref, [])
        kinds = {
            r[0]
            for r in con.execute(
                f"SELECT DISTINCT entity_type FROM _x WHERE check_ref = {sql_str(ref)}"
            ).fetchall()
        }
        rec_kinds = set(RECORD_KEYS) | {"record", "account_day", "charge"}
        named = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT split_part(source_report, ' ', 1) FROM _x "
                f"WHERE check_ref = {sql_str(ref)} AND coalesce(source_report, '') <> ''"
            ).fetchall()
        }
        if len(reps) == 1 and kinds <= rec_kinds and named <= {reps[0]}:
            by_rep.setdefault(reps[0], []).append(ref)
    for slug, refs in by_rep.items():
        nm = d.report(slug).name
        inlist = ", ".join(sql_str(r) for r in refs)
        keys = _details(con, f"x.check_ref IN ({inlist})")
        rec_names = set(rec_sql[slug][1]) if rec_sql.get(slug) else set()
        keys = [k for k in keys if k not in rec_names and k not in ("lan", "customer_id")]
        extra = (
            ", concat_ws('; ', "
            + ", ".join(
                f"CASE WHEN json_extract_string(x.details, {sql_str('$.' + k)}) IS NOT NULL "
                f"THEN {sql_str(k + ': ')} || "
                f"json_extract_string(x.details, {sql_str('$.' + k)}) END"
                for k in keys
            )
            + ') AS "Test details"'
            if keys
            else ""
        )
        record_file("1 By report", f"{nm} - tests on this report only",
                    f"{len(refs)} tests that read only the {nm}: " + ", ".join(sorted(refs)),
                    sorted(refs), f"x.check_ref IN ({inlist})", slug, extra)  # fmt: skip
    # 2. By test: the rest, each with its own detail columns.
    done = {r for refs in by_rep.values() for r in refs} | {"DCI-02", "CRC-01"}
    for ref in [r["ref"] for r in rows if r["ref"] in with_exc and r["ref"] not in done]:
        where = f"x.check_ref = {sql_str(ref)}"
        keys = _details(con, where)
        extra = "".join(
            f", json_extract_string(x.details, {sql_str('$.' + k)}) AS {quote_ident(k)}"
            for k in keys
        )
        reps = con.execute(
            f"SELECT DISTINCT report FROM _xlink l JOIN _x x USING (xid) WHERE {where}"
        ).fetchall()
        named = {
            r[0]
            for r in con.execute(
                "SELECT DISTINCT split_part(source_report, ' ', 1) FROM _x x "
                f"WHERE {where} AND coalesce(source_report, '') <> ''"
            ).fetchall()
        }
        slug = reps[0][0] if len(reps) == 1 and named <= {reps[0][0]} else None
        name = f"{ref} {title.get(ref, '')}".strip()
        if slug and rec_sql.get(slug):
            taken = {c.lower() for c in rec_sql[slug][1]} | {"lan", "customer_id"}
            extra = "".join(
                f", json_extract_string(x.details, {sql_str('$.' + k)}) AS {quote_ident(k)}"
                for k in keys
                if k.lower() not in taken
            )
            record_file("2 By test", name, f"{ref}: exceptions with the {d.report(slug).name} "
                        "record behind each", [ref], where, slug, extra)  # fmt: skip
            continue
        # A group (branch, agent, month ...) or several reports: the loan where there is one.
        taken = {
            "lan", "customer name", "customer id", "customer_id", "branch", "product",
            "disbursement date", "disbursement amount", "source report", "source row",
        }  # fmt: skip
        extra = "".join(
            f", json_extract_string(x.details, {sql_str('$.' + k)}) AS {quote_ident(k)}"
            for k in keys
            if k.lower() not in taken
        )
        q = f"""SELECT {exc_cols}{extra},
                       x.lan_key AS "LAN", pn.customer_name AS "Customer name",
                       coalesce(p.customer_id, x.cust_key) AS "Customer ID",
                       p.branch_code AS "Branch", p.product_type AS "Product",
                       p.disbursement_date AS "Disbursement date",
                       p.disbursement_amount AS "Disbursement amount",
                       p.closing_pos AS "POS (latest month)", p.dpd AS "DPD (latest month)",
                       x.source_report AS "Source report", x.source_row_no AS "Source row"
                {base}
                LEFT JOIN _pprof p ON p.lan = x.lan_key
                LEFT JOIN _pnames pn ON pn.customer_id = coalesce(p.customer_id, x.cust_key)
                {order}"""
        path = fit(out_dir / "2 By test", _slug(name))
        n = write(q, path, where)
        high = con.execute(
            f"SELECT count(*) FROM _x x WHERE {where} AND severity = 'High'"
        ).fetchall()[0][0]
        out.append(OutFile("2 By test", name, f"{ref}: exceptions with every detail the test "
                           "produced", [ref], n, high, path))  # fmt: skip
    return out


def required_by_test(d: Dictionary | None = None) -> dict[str, list[str]]:
    """Each test's client reports (its ``-- requires:`` line, else the program's reports)."""
    from bcfee.checks import load_catalog
    from bcfee.checks.engine import _load_impl, checks_dir, required_reports

    d = d or load_dictionary()
    root = Path(checks_dir())
    out: dict[str, list[str]] = {}
    for ref, spec in load_catalog(root, ("a4a", "a4b")).items():
        try:
            impl = _load_impl(spec, root)
        except Exception:  # noqa: BLE001 - a broken file only loses the grouping
            impl = None
        out[ref] = required_reports(spec, impl, d)
    return out
