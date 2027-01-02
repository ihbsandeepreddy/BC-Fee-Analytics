"""SQL toolkit for check implementations.

**Output contract.** A check query returns one row per exception. Only ``entity_id`` is
required; these columns are recognised by name and everything else goes into ``details``
(JSON):

======================  ===========================================================
``entity_id``           the LAN, receipt, customer, report, ``product|date`` ...
``entity_type``         defaults to the spec's ``entity``
``severity``            High / Medium / Low; else the severity rules, else Medium
``amount_at_risk``      defaults to the spec's ``amount_at_risk`` column if returned
``expected``/``actual`` any type, stored as text
``difference``          numeric
``as_on_date``          tape the exception relates to
``source_report``       report slug; defaults to the first required report
``source_load_id``      ``_load_id`` of the row, for drill-down
``source_row_no``       ``_row_no`` of the row
``reason``              short text of why the row is an exception (kept in details)
======================  ===========================================================

**Header directives** (comment lines anywhere in the file)::

    -- requires: loan_master, ead          report slugs that must be received
    -- population: SELECT count(*) FROM v_loan
    -- param tolerance_abs = 1             implementation default when the spec has none
    -- severity high = amount_at_risk >= 1000000

**Placeholders.** ``{{name}}`` is replaced by a SQL literal of a parameter or a context
value: ``period_start``, ``period_end``, ``as_on_date`` (latest tape), ``prev_tape``.

**Placeholders** also include the engagement settings (``settings.yaml`` in the
engagement folder, see :mod:`bcfee.settings`): ``threshold`` (rupees), ``fy_start``,
``fy_end``, ``holidays``.

**Helper views** created for every run (see :func:`install`). Months are month-end dates.

* ``v_portfolio``  Portfolio file with ``month`` (REPORT_MONTH, else the load's period end)
  and ``is_live`` (not written off, sold or closed) and ``is_standard`` (live, DPD 0 to 90)
* ``v_months`` / ``v_tapes``  every portfolio month with the previous one
* ``v_customer``   Customer Master, latest row per customer; ``v_customer_m`` all months
* ``v_disb``       one row per disbursed LAN: register first, portfolio as fallback, with
  ``tranche`` (month of disbursement) and ``product_type``
* ``v_coll``       collections with ``month`` and ``is_reversed``
* ``v_events``     write-off / restructure / reschedule / transfer events with ``month``
* ``v_complaints`` complaints with ``quarter`` (quarter start)
* ``v_std_aum``    month x product: opening, closing and average Standard AUM
* ``v_tranche``    month x tranche: 90+DPD POS, disbursed amount, 90+DPD %, slab, average
  Standard AUM
* ``v_mom``        one row per loan and pair of months that differ in a way a test looks at (left or
  joined the file, status, balance, amounts paid, dates, rate, DPD, NPA): this month's values
  and last month's as ``p_...``; empty until two months are loaded
* ``v_moves``      month x branch x product x tranche x DPD bucket moved from and to: loans, POS
  before and after, principal paid in the month
* ``v_fee_moves``  month x product: the change in the BC fee split into AUM, mix, slab and days
* ``v_fee_recomputed``  month x fee code (F1 to F9): our recomputed fee from the reports
* ``v_fee_booked``      month x fee code: booked fee (ledger, excluding ESTIMATE lines)
* ``v_fee_compare``     the two side by side with the difference (booked - recomputed)
* ``v_run_exceptions``  exceptions of the checks already run in this run (see engine)

**Macros**: the fee grid (:mod:`bcfee.feegrid`), plus ``days(a, b)``, ``mdiff(a, b)``,
``month_end(d)``, ``q_start(d)``, ``yn(flag)`` (NULL flag = false).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import duckdb

from bcfee import limits
from bcfee.feegrid import macros_sql
from bcfee.storage.engagement import Engagement
from bcfee.types import sql_str

_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def literal(v: Any) -> str:
    """A Python value as a DuckDB SQL literal."""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int | float | Decimal):
        return repr(v) if not isinstance(v, Decimal) else str(v)
    if isinstance(v, datetime):
        return f"TIMESTAMP {sql_str(v.isoformat(sep=' '))}"
    if isinstance(v, date):
        return f"DATE {sql_str(v.isoformat())}"
    if isinstance(v, list | tuple):
        return "[" + ", ".join(literal(x) for x in v) + "]"
    if isinstance(v, dict):
        items = ", ".join(f"{sql_str(str(k))}: {literal(x)}" for k, x in v.items())
        return "MAP {" + items + "}"
    return sql_str(str(v))


def render(sql: str, values: dict[str, Any]) -> str:
    """Replace ``{{name}}`` placeholders; an unknown name is an error."""

    def sub(m: re.Match) -> str:
        name = m.group(1)
        if name not in values:
            raise KeyError(f"unknown placeholder {{{{{name}}}}}")
        return literal(values[name])

    return _PLACEHOLDER.sub(sub, sql)


_VIEWS = """
CREATE OR REPLACE TEMP MACRO days(a, b) AS date_diff('day', a, b);
CREATE OR REPLACE TEMP MACRO mdiff(a, b) AS (year(b) - year(a)) * 12 + month(b) - month(a);
CREATE OR REPLACE TEMP MACRO month_end(d) AS last_day(d);
CREATE OR REPLACE TEMP MACRO q_start(d) AS date_trunc('quarter', d)::DATE;
CREATE OR REPLACE TEMP MACRO instalment_days(f) AS
  CASE upper(left(trim(f), 1)) WHEN 'W' THEN 7 WHEN 'F' THEN 14 WHEN 'B' THEN 14
    WHEN 'M' THEN 30.4375 WHEN 'Q' THEN 91.3125 END;
CREATE OR REPLACE TEMP MACRO yn(f) AS coalesce(f, FALSE);
CREATE OR REPLACE TEMP VIEW v_portfolio AS
  SELECT *, is_live AND coalesce(dpd, 0) BETWEEN 0 AND 90 AS is_standard
  FROM (
    SELECT * REPLACE (
             coalesce(write_off_flag, CASE WHEN book_status = 'WRITTEN_OFF' THEN TRUE END)
               AS write_off_flag),
           last_day(coalesce(report_month, _tape_date)) AS month,
           -- on the Bank's live book: not written off, sold or closed
           coalesce(book_status, 'LIVE') = 'LIVE' AND NOT coalesce(write_off_flag, FALSE) AS is_live
    FROM silver_portfolio);
CREATE OR REPLACE TEMP VIEW v_extra AS
  WITH k AS (
    SELECT lan, month FROM v_portfolio WHERE lan IS NOT NULL GROUP BY ALL HAVING count(*) > 1),
  c AS (
    SELECT _load_id, _row_no, lan, month, closing_pos,
           hash(*COLUMNS(lambda c: NOT starts_with(c, '_'))) AS _same
    FROM v_portfolio SEMI JOIN k USING (lan, month))
  SELECT * EXCLUDE (_same, _copy),
         -- counts a repeated loan once without a DISTINCT, which would need all of them in memory
         row_number() OVER (PARTITION BY lan, month ORDER BY _load_id, _row_no) = 1 AS is_first
  FROM (
    SELECT *, row_number() OVER (PARTITION BY lan, month, _same ORDER BY _load_id, _row_no) AS _copy
    FROM c) WHERE _copy > 1;
CREATE OR REPLACE TEMP VIEW v_months AS
  SELECT month, lag(month) OVER (ORDER BY month) AS prev_month
  FROM (SELECT DISTINCT month FROM v_portfolio);
CREATE OR REPLACE TEMP VIEW v_tapes AS SELECT month AS tape, prev_month AS prev_tape FROM v_months;
CREATE OR REPLACE TEMP VIEW v_customer_m AS
  SELECT *, last_day(coalesce(report_month, _tape_date)) AS month FROM silver_customer_master;
CREATE OR REPLACE TEMP VIEW v_customer AS
  SELECT * EXCLUDE (_rn) FROM (
    SELECT *, row_number() OVER (PARTITION BY customer_id ORDER BY month DESC, _row_no) AS _rn
    FROM v_customer_m WHERE customer_id IS NOT NULL) WHERE _rn = 1;
CREATE OR REPLACE TEMP VIEW v_loan AS
  SELECT * EXCLUDE (_rn) FROM (
    SELECT *, row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) AS _rn
    FROM v_portfolio WHERE lan IS NOT NULL) WHERE _rn = 1;
-- each loan as in the latest month it is in: what the fee, the register and the loan lists need
CREATE OR REPLACE TEMP VIEW v_last AS
  SELECT * EXCLUDE (_rn) FROM (
    SELECT lan, customer_id, branch_code, product_type, disbursement_date, disbursement_amount,
           closing_pos, dpd, asset_class,
           row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) AS _rn
    FROM v_portfolio WHERE lan IS NOT NULL) WHERE _rn = 1;
-- every loan of the Disbursement register and the Portfolio file, the register's terms first
CREATE OR REPLACE TEMP VIEW v_disb AS
  WITH reg AS (
    SELECT * EXCLUDE (_rn) FROM (
      SELECT lan, customer_id, branch_code, product_type, disbursement_date, disbursement_amount,
             disbursement_mode, old_lan, _row_no, _load_id,
             row_number() OVER (PARTITION BY lan ORDER BY _row_no) AS _rn
      FROM silver_disbursements WHERE lan IS NOT NULL) WHERE _rn = 1)
  SELECT coalesce(reg.lan, pf.lan) AS lan,
         coalesce(reg.customer_id, pf.customer_id) AS customer_id,
         coalesce(reg.branch_code, pf.branch_code) AS branch_code,
         coalesce(reg.product_type, pf.product_type) AS product_type,
         coalesce(reg.disbursement_date, pf.disbursement_date) AS disbursement_date,
         coalesce(reg.disbursement_amount, pf.disbursement_amount) AS disbursement_amount,
         reg.disbursement_mode, reg.old_lan, reg.lan IS NOT NULL AS in_register,
         last_day(coalesce(reg.disbursement_date, pf.disbursement_date)) AS tranche,
         -- the fee follows the product of the Portfolio file, as the balances of the tranche do
         coalesce(pf.product_type, reg.product_type) AS fee_product,
         pf.closing_pos, pf.dpd, pf.asset_class, reg._row_no, reg._load_id
  FROM reg FULL OUTER JOIN v_last pf ON pf.lan = reg.lan;
CREATE OR REPLACE TEMP VIEW v_profile AS
  SELECT lan, customer_id, branch_code, product_type, disbursement_date, disbursement_amount,
         closing_pos, dpd, asset_class, coalesce(dpd, 0) > 90 AS npa_flag
  FROM v_disb;
CREATE OR REPLACE TEMP VIEW v_coll AS
  SELECT *, last_day(receipt_date) AS month, coalesce(reversal_flag, FALSE) AS is_reversed
  FROM silver_collections;
CREATE OR REPLACE TEMP VIEW v_events AS
  SELECT *, last_day(event_date) AS month FROM silver_loan_events;
CREATE OR REPLACE TEMP VIEW v_complaints AS
  SELECT *, date_trunc('quarter', complaint_date)::DATE AS quarter FROM silver_complaints;
CREATE OR REPLACE TEMP VIEW v_std_aum AS
  WITH c AS (
    SELECT p.month, coalesce(p.product_type, 'NOT MAPPED') AS product_type,
           sum(CASE WHEN p.is_standard THEN p.closing_pos ELSE 0 END) AS closing_std,
           sum(CASE WHEN p.is_standard AND x.lan IS NULL THEN p.closing_pos ELSE 0 END)
             AS closing_std_once,
           sum(p.closing_pos) AS closing_total, count(*) AS loans, count(x.lan) AS dup_rows,
           count(*) FILTER (WHERE x.is_first) AS dup_loans,
           sum(CASE WHEN x.lan IS NOT NULL THEN p.closing_pos ELSE 0 END) AS dup_pos
    FROM v_portfolio p LEFT JOIN v_extra x ON x._load_id = p._load_id AND x._row_no = p._row_no
    GROUP BY ALL)
  SELECT c.month, c.product_type, c.loans, c.closing_total,
         coalesce(p.closing_std, c.closing_std) AS opening_std, c.closing_std,
         (coalesce(p.closing_std, c.closing_std) + c.closing_std) / 2 AS avg_std,
         day(c.month) AS days,
         (coalesce(p.closing_std_once, c.closing_std_once) + c.closing_std_once) / 2
           AS avg_std_once,
         c.dup_loans, c.dup_rows, c.dup_pos
  FROM c JOIN v_months m ON m.month = c.month
  LEFT JOIN c p ON p.month = m.prev_month AND p.product_type = c.product_type;
CREATE OR REPLACE TEMP VIEW v_tranche AS
  WITH t AS (
    SELECT p.month, coalesce(p.product_type, d.fee_product, 'NOT MAPPED') AS product_type,
           coalesce(d.branch_code, p.branch_code, '(blank)') AS branch_code, d.tranche,
           sum(CASE WHEN p.dpd > 90 AND p.is_live
                    THEN p.closing_pos ELSE 0 END) AS gnpa_pos,
           sum(CASE WHEN coalesce(p.write_off_flag, FALSE) THEN p.closing_pos ELSE 0 END)
             AS wo_pos,
           sum(CASE WHEN p.is_standard THEN p.closing_pos ELSE 0 END) AS closing_std,
           sum(CASE WHEN p.dpd > 90 AND p.is_live AND x.lan IS NULL
                    THEN p.closing_pos ELSE 0 END) AS gnpa_once,
           sum(CASE WHEN coalesce(p.write_off_flag, FALSE) AND x.lan IS NULL
                    THEN p.closing_pos ELSE 0 END) AS wo_once,
           sum(CASE WHEN p.is_standard AND x.lan IS NULL THEN p.closing_pos ELSE 0 END)
             AS closing_std_once,
           count(*) FILTER (WHERE x.is_first) AS dup_loans, count(x.lan) AS dup_rows,
           sum(CASE WHEN x.lan IS NOT NULL THEN p.closing_pos ELSE 0 END) AS dup_pos
    FROM v_portfolio p JOIN v_disb d ON d.lan = p.lan
    LEFT JOIN v_extra x ON x._load_id = p._load_id AND x._row_no = p._row_no
    WHERE d.tranche IS NOT NULL GROUP BY ALL),
  amt AS (
    SELECT coalesce(fee_product, 'NOT MAPPED') AS product_type,
           coalesce(branch_code, '(blank)') AS branch_code, tranche,
           sum(disbursement_amount) AS disbursed, count(*) AS loans
    FROM v_disb WHERE tranche IS NOT NULL GROUP BY ALL)
  SELECT t.month, t.product_type, t.branch_code, t.tranche,
         t.branch_code || '|' || strftime(t.tranche, '%Y%m') AS tranche_id,
         amt.loans, amt.disbursed, t.gnpa_pos, t.wo_pos, t.gnpa_pos + t.wo_pos AS pos_90,
         round(100.0 * (t.gnpa_pos + t.wo_pos) / nullif(amt.disbursed, 0), 4) AS dpd90_pct,
         perf_slab(100.0 * (t.gnpa_pos + t.wo_pos) / nullif(amt.disbursed, 0)) AS slab,
         perf_fee_pct(100.0 * (t.gnpa_pos + t.wo_pos) / nullif(amt.disbursed, 0)) AS perf_pct,
         coalesce(base_rate_pct(t.product_type), 0) AS base_pct,
         CASE WHEN m.prev_month IS NULL THEN t.closing_std ELSE coalesce(p.closing_std, 0) END
           AS opening_std, t.closing_std,
         (CASE WHEN m.prev_month IS NULL THEN t.closing_std ELSE coalesce(p.closing_std, 0) END
          + t.closing_std) / 2 AS avg_std,
         day(t.month) AS days,
         t.gnpa_once, t.wo_once,
         round(100.0 * (t.gnpa_once + t.wo_once) / nullif(amt.disbursed, 0), 4) AS dpd90_once,
         perf_fee_pct(100.0 * (t.gnpa_once + t.wo_once) / nullif(amt.disbursed, 0))
           AS perf_pct_once,
         CASE WHEN m.prev_month IS NULL THEN t.closing_std_once
              ELSE coalesce(p.closing_std_once, 0) END AS opening_std_once,
         t.closing_std_once,
         (CASE WHEN m.prev_month IS NULL THEN t.closing_std_once
               ELSE coalesce(p.closing_std_once, 0) END + t.closing_std_once) / 2 AS avg_std_once,
         t.dup_loans, t.dup_rows, t.dup_pos
  FROM t JOIN amt USING (product_type, branch_code, tranche)
  JOIN v_months m ON m.month = t.month
  LEFT JOIN t p ON p.month = m.prev_month AND p.product_type = t.product_type
    AND p.branch_code = t.branch_code AND p.tranche = t.tranche;
CREATE OR REPLACE TEMP VIEW v_loan_rows AS
  SELECT lan, month, accounting_irr, asset_class, balance_tenure, branch_code, branch_name,
         business_vertical, closing_pos, customer_id, disbursement_amount, disbursement_date,
         dpd, drs_int, drs_pos, emi_frequency, interest_paid, is_live, maturity_date, max_dpd,
         npa_tagging_date, original_tenure, principal_paid, product_category_new, product_id,
         product_type, sanction_amount, sanctioned_date, state, book_status, _load_id, _row_no
  FROM v_portfolio WHERE lan IS NOT NULL;
CREATE OR REPLACE TEMP VIEW v_first AS
  WITH k AS (
    SELECT lan, month FROM v_loan_rows GROUP BY ALL HAVING count(*) > 1),
  r AS (
    SELECT _load_id, _row_no FROM v_loan_rows SEMI JOIN k USING (lan, month)
    QUALIFY row_number() OVER (PARTITION BY lan, month ORDER BY _load_id, _row_no) > 1)
  SELECT *, CASE WHEN NOT is_live THEN CASE coalesce(book_status, 'WRITTEN_OFF')
                   WHEN 'SOLD' THEN 'Sold' WHEN 'CLOSED' THEN 'Closed' ELSE 'Written off' END
                 WHEN coalesce(dpd, 0) <= 0 THEN 'DPD 0' WHEN dpd <= 30 THEN 'DPD 1-30'
                 WHEN dpd <= 60 THEN 'DPD 31-60' WHEN dpd <= 90 THEN 'DPD 61-90'
                 ELSE 'DPD above 90' END AS bucket
  FROM v_loan_rows ANTI JOIN r USING (_load_id, _row_no);
CREATE OR REPLACE TEMP VIEW v_pair AS
  WITH c AS (
    SELECT f.*, m.prev_month FROM v_first f JOIN v_months m ON m.month = f.month
    WHERE m.prev_month IS NOT NULL),
  p AS (
    SELECT f.*, m.month AS next_month FROM v_first f JOIN v_months m ON m.prev_month = f.month)
  SELECT coalesce(c.lan, p.lan) AS lan, coalesce(c.month, p.next_month) AS month,
         coalesce(c.prev_month, p.month) AS prev_month,
         c.lan IS NOT NULL AS is_here, p.lan IS NOT NULL AS was_here,
         coalesce(c.customer_id, p.customer_id) AS customer_id, p.customer_id AS p_customer_id,
         coalesce(c.branch_code, p.branch_code) AS branch_code, p.branch_code AS p_branch_code,
         coalesce(c.branch_name, p.branch_name) AS branch_name, p.branch_name AS p_branch_name,
         coalesce(c.state, p.state) AS state, p.state AS p_state,
         coalesce(c.product_type, p.product_type) AS product_type, p.product_type AS p_product_type,
         coalesce(c.product_id, p.product_id) AS product_id, p.product_id AS p_product_id,
         coalesce(c.business_vertical, p.business_vertical) AS business_vertical,
         p.business_vertical AS p_business_vertical,
         coalesce(c.disbursement_date, p.disbursement_date) AS disbursement_date,
         p.disbursement_date AS p_disbursement_date,
         coalesce(c.disbursement_amount, p.disbursement_amount) AS disbursement_amount,
         p.disbursement_amount AS p_disbursement_amount,
         c.sanction_amount, p.sanction_amount AS p_sanction_amount,
         c.sanctioned_date, p.sanctioned_date AS p_sanctioned_date,
         c.maturity_date, p.maturity_date AS p_maturity_date,
         c.original_tenure, p.original_tenure AS p_original_tenure,
         c.balance_tenure, p.balance_tenure AS p_balance_tenure,
         c.emi_frequency, p.emi_frequency AS p_emi_frequency,
         c.accounting_irr, p.accounting_irr AS p_accounting_irr,
         c.principal_paid, p.principal_paid AS p_principal_paid,
         c.interest_paid, p.interest_paid AS p_interest_paid,
         c.drs_pos, p.drs_pos AS p_drs_pos,
         c.drs_int, p.drs_int AS p_drs_int,
         c.dpd, p.dpd AS p_dpd,
         c.max_dpd, p.max_dpd AS p_max_dpd,
         c.npa_tagging_date, p.npa_tagging_date AS p_npa_tagging_date,
         c.asset_class, p.asset_class AS p_asset_class,
         c.product_category_new, p.product_category_new AS p_product_category_new,
         c.is_live, p.is_live AS p_is_live,
         c.closing_pos, p.closing_pos AS p_closing_pos,
         c.bucket, p.bucket AS p_bucket,
         coalesce(c._load_id, p._load_id) AS _load_id, coalesce(c._row_no, p._row_no) AS _row_no
  FROM c FULL OUTER JOIN p ON p.lan = c.lan AND p.next_month = c.month;
-- The instalment count did not move with the time gone by: one that counts instalments gone by
-- (by_gone) has to go up, one that counts instalments left has to come down.
CREATE OR REPLACE TEMP MACRO tenure_behind(now, before, gap, f, by_gone) AS
  CASE WHEN by_gone THEN now < before + round(gap / instalment_days(f))
                               - CASE WHEN instalment_days(f) <= 14 THEN 1 ELSE 0 END
       ELSE now > greatest(before - round(gap / instalment_days(f))
                             + CASE WHEN instalment_days(f) <= 14 THEN 1 ELSE 0 END, 0) END;
-- Whether BALANCE_TENURE counts instalments gone by (some Bank files) or instalments left: the
-- one most live loans agree with by their dates.
CREATE OR REPLACE TEMP VIEW v_tenure AS
  SELECT coalesce(count(*) FILTER (WHERE abs(balance_tenure - gone) < abs(balance_tenure - to_go))
                    > count(*) / 2, FALSE) AS by_gone
  FROM (SELECT balance_tenure,
               date_diff('day', disbursement_date, month) / instalment_days(emi_frequency) AS gone,
               date_diff('day', month, maturity_date) / instalment_days(emi_frequency) AS to_go
        FROM v_portfolio WHERE is_live AND maturity_date > month)
  WHERE abs(balance_tenure - gone) <> abs(balance_tenure - to_go);
CREATE OR REPLACE TEMP VIEW v_mom AS
  SELECT *, date_diff('day', prev_month, month) AS gap_days,
         principal_paid - p_principal_paid AS principal_moved,
         interest_paid - p_interest_paid AS interest_moved
  FROM v_pair
  WHERE NOT (is_here AND was_here) OR is_live <> p_is_live OR closing_pos > p_closing_pos
     OR abs((p_closing_pos - closing_pos) - (principal_paid - p_principal_paid)) > 1
     OR principal_paid < p_principal_paid OR interest_paid < p_interest_paid
     OR customer_id <> p_customer_id OR branch_code <> p_branch_code OR product_id <> p_product_id
     OR business_vertical <> p_business_vertical OR product_type <> p_product_type
     OR sanction_amount <> p_sanction_amount
     OR disbursement_amount <> p_disbursement_amount OR disbursement_date <> p_disbursement_date
     OR sanctioned_date <> p_sanctioned_date OR maturity_date <> p_maturity_date
     OR original_tenure <> p_original_tenure OR emi_frequency <> p_emi_frequency
     OR abs(accounting_irr - p_accounting_irr) > 0.001 OR dpd < p_dpd OR max_dpd < p_max_dpd
     OR (p_npa_tagging_date IS NOT NULL AND npa_tagging_date IS DISTINCT FROM p_npa_tagging_date)
     OR (asset_class <> p_asset_class)
     -- the instalment count did not move with the days gone by (as in DTL-09)
     OR (is_live AND p_is_live AND closing_pos > 0
         AND tenure_behind(balance_tenure, p_balance_tenure,
               date_diff('day', prev_month, month), emi_frequency,
               (SELECT by_gone FROM v_tenure)))
     OR (p_dpd > 0 AND closing_pos <= 0 AND p_closing_pos > 0)
     OR (NOT is_live AND closing_pos <> p_closing_pos)
     OR interest_paid - p_interest_paid > p_closing_pos * accounting_irr / 100 / 12;
CREATE OR REPLACE TEMP VIEW v_moves AS
  SELECT month, prev_month, coalesce(branch_code, '(blank)') AS branch_code,
         coalesce(product_type, 'NOT MAPPED') AS product_type,
         last_day(disbursement_date) AS tranche,
         CASE WHEN was_here THEN p_bucket WHEN disbursement_date > prev_month THEN 'New loan'
              ELSE 'Not in the file' END AS moved_from,
         CASE WHEN is_here THEN bucket ELSE 'Not in the file' END AS moved_to,
         any_value(state) AS state, count(*) AS loans,
         coalesce(sum(p_closing_pos), 0) AS pos_before, coalesce(sum(closing_pos), 0) AS pos_after,
         coalesce(sum(principal_paid - p_principal_paid), 0) AS principal_moved,
         coalesce(sum(disbursement_amount)
                  FILTER (WHERE NOT was_here AND disbursement_date > prev_month), 0)
           AS disbursed
  FROM v_pair GROUP BY ALL;
CREATE OR REPLACE TEMP VIEW v_fee_tranche AS
  SELECT *, avg_std * base_pct / 100 * days / 365 AS base_fee,
         CASE WHEN product_type IN ('MFI', 'BMS', 'BSS')
              THEN avg_std * perf_pct / 100 * days / 365 ELSE 0 END AS perf_fee,
         avg_std * base_pct / 100 * days / 365
           + CASE WHEN product_type IN ('MFI', 'BMS', 'BSS')
                  THEN avg_std * perf_pct / 100 * days / 365 ELSE 0 END AS total_fee,
         avg_std_once * base_pct / 100 * days / 365 AS base_fee_once,
         CASE WHEN product_type IN ('MFI', 'BMS', 'BSS')
              THEN avg_std_once * perf_pct_once / 100 * days / 365 ELSE 0 END AS perf_fee_once
  FROM v_tranche;
CREATE OR REPLACE TEMP VIEW v_fee_moves AS
  WITH t AS (
      SELECT product_type, branch_code, tranche, month, avg_std, days,
             base_pct
               + CASE WHEN product_type IN ('MFI', 'BMS', 'BSS') THEN perf_pct ELSE 0 END AS rate
      FROM v_fee_tranche),
  x AS (
    SELECT coalesce(c.product_type, p.product_type) AS product_type, m.month, m.prev_month,
           day(m.month) AS d1, day(m.prev_month) AS d0,
           coalesce(c.avg_std, 0) AS a1, coalesce(p.avg_std, 0) AS a0,
           coalesce(c.rate, p.rate) AS r1, coalesce(p.rate, c.rate) AS r0
    FROM (SELECT t.*, m.prev_month FROM t JOIN v_months m USING (month)
          WHERE m.prev_month IS NOT NULL) c
    FULL OUTER JOIN (
      SELECT t.*, m.month AS next_month FROM t JOIN v_months m ON m.prev_month = t.month) p
      ON p.next_month = c.month AND p.product_type = c.product_type
      AND p.branch_code = c.branch_code AND p.tranche = c.tranche
    JOIN v_months m ON m.month = coalesce(c.month, p.next_month)),
  s AS (
    SELECT product_type, month, prev_month, sum(a0 * r0 * d0) / 36500 AS fee_before,
           sum(a1 * r1 * d1) / 36500 AS fee,
           sum(a0 * r0 * (d1 - d0)) / 36500 AS due_to_days,
           sum(a1 * (r1 - r0) * d1) / 36500 AS due_to_slab,
           (sum(a1) - sum(a0)) * coalesce(sum(a0 * r0) / nullif(sum(a0), 0), 0)
             * any_value(d1) / 36500 AS due_to_aum
    FROM x GROUP BY ALL)
  SELECT *, fee - fee_before - due_to_aum - due_to_slab - due_to_days AS due_to_mix FROM s;
CREATE OR REPLACE TEMP VIEW v_complaint_rate AS
  WITH c AS (
    SELECT quarter, count(DISTINCT coalesce(customer_id, '') || '|' || coalesce(lan, '') || '|'
                          || coalesce(CAST(complaint_date AS VARCHAR), complaint_id)) AS complaints
    FROM v_complaints WHERE quarter IS NOT NULL GROUP BY ALL),
  base AS (
    SELECT month, count(DISTINCT customer_id) AS customers
    FROM v_customer_m WHERE coalesce(customer_status, 'ACTIVE') <> 'CLOSED' GROUP BY ALL)
  SELECT c.quarter, c.complaints, b.customers,
         round(100.0 * c.complaints / nullif(b.customers, 0), 4) AS complaints_pct,
         clawback_slab(100.0 * c.complaints / nullif(b.customers, 0)) AS slab,
         clawback_pct(100.0 * c.complaints / nullif(b.customers, 0)) AS deduction_pct
  FROM c LEFT JOIN base b ON b.month = c.quarter - INTERVAL 1 DAY;
CREATE OR REPLACE TEMP VIEW v_fee_recomputed AS
  WITH base AS (
    SELECT month AS fee_month,
           CASE WHEN product_type IN ('MFI', 'BMS') THEN 'F1' WHEN product_type = 'BSS' THEN 'F3'
                WHEN product_type = 'OTHER' THEN 'F7' END AS fee_code,
           sum(avg_std * base_rate_pct(product_type) / 100 * days / 365) AS fee,
           sum(avg_std_once * base_rate_pct(product_type) / 100 * days / 365) AS fee_once,
           sum(dup_loans) AS dup_loans, sum(dup_rows) AS dup_rows, sum(dup_pos) AS dup_pos
    FROM v_std_aum WHERE base_rate_pct(product_type) IS NOT NULL GROUP BY ALL),
  perf AS (
    SELECT month AS fee_month,
           CASE WHEN product_type IN ('MFI', 'BMS') THEN 'F1' ELSE 'F3' END AS fee_code,
           sum(avg_std * perf_pct / 100 * days / 365) AS fee,
           sum(avg_std_once * perf_pct_once / 100 * days / 365) AS fee_once
    FROM v_tranche WHERE product_type IN ('MFI', 'BMS', 'BSS') GROUP BY ALL),
  coll AS (
    SELECT month AS fee_month, 'F2' AS fee_code,
           sum(collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100) AS fee
    FROM v_coll WHERE NOT is_reversed AND dpd_month_start > 90 GROUP BY ALL),
  chg AS (
    SELECT last_day(charge_date) AS fee_month, 'F4' AS fee_code,
           sum((coalesce(charge_amount, 0) - coalesce(waiver_amount, 0)
                - coalesce(refund_amount, 0)) * charges_share_pct() / 100) AS fee
    FROM silver_charges GROUP BY ALL),
  liab AS (
    SELECT last_day(account_opening_date) AS fee_month, 'F5' AS fee_code,
           sum(account_fee(account_type, opening_amount)) AS fee
    FROM silver_accounts_opened WHERE NOT coalesce(renewal_flag, FALSE) GROUP BY ALL
    UNION ALL
    SELECT last_day(transaction_date), 'F5', sum(txn_fee(transaction_amount))
    FROM silver_cash_transactions WHERE transaction_status = 'SUCCESS' GROUP BY ALL),
  ins AS (
    SELECT last_day(insurance_date) AS fee_month, 'F6' AS fee_code,
           sum(insurance_fee(insurance_type)) AS fee
    FROM silver_insurance
    WHERE policy_cancellation_date IS NULL
       OR date_diff('day', insurance_date, policy_cancellation_date) > free_look_days()
    GROUP BY ALL),
  sch AS (
    SELECT last_day(scheme_date) AS fee_month, 'F8' AS fee_code,
           sum(scheme_fee(scheme_type, scheme_date)) AS fee
    FROM silver_scheme_enrolments
    WHERE NOT coalesce(renewal_flag, FALSE) AND NOT coalesce(reversal_flag, FALSE)
    GROUP BY ALL),
  rest AS (
    SELECT * FROM coll UNION ALL SELECT * FROM chg UNION ALL SELECT * FROM liab
    UNION ALL SELECT * FROM ins UNION ALL SELECT * FROM sch),
  pre AS (
    SELECT * FROM base UNION ALL SELECT *, 0, 0, 0 FROM perf
    UNION ALL SELECT *, fee, 0, 0, 0 FROM rest),
  q AS (
    SELECT date_trunc('quarter', fee_month)::DATE AS quarter, sum(fee) AS fees,
           sum(fee_once) AS fees_once
    FROM pre GROUP BY ALL),
  claw AS (
    SELECT last_day(q.quarter + INTERVAL 3 MONTH) AS fee_month, 'F9' AS fee_code,
           -1 * q.fees * clawback_pct(c.complaints_pct) / 100 AS fee,
           -1 * q.fees_once * clawback_pct(c.complaints_pct) / 100 AS fee_once,
           0 AS dup_loans, 0 AS dup_rows, 0 AS dup_pos
    FROM q JOIN v_complaint_rate c ON c.quarter = q.quarter)
  SELECT fee_month, fee_code, CAST(sum(fee) AS DECIMAL(18,2)) AS recomputed_fee,
         CAST(sum(fee_once) AS DECIMAL(18,2)) AS recomputed_once,
         CAST(sum(dup_loans) AS BIGINT) AS dup_loans, CAST(sum(dup_rows) AS BIGINT) AS dup_rows,
         CAST(sum(dup_pos) AS DECIMAL(18,2)) AS dup_pos
  FROM (SELECT * FROM pre UNION ALL SELECT * FROM claw)
  WHERE fee_month IS NOT NULL GROUP BY ALL;
CREATE OR REPLACE TEMP VIEW v_fee_booked AS
  SELECT last_day(fee_month) AS fee_month, fee_code,
         CAST(sum(fee_amount) AS DECIMAL(18,2)) AS booked_fee
  FROM silver_fee_ledger WHERE coalesce(entry_type, 'INVOICE') <> 'ESTIMATE'
  GROUP BY ALL;
CREATE OR REPLACE TEMP VIEW v_fee_compare AS
  SELECT coalesce(r.fee_month, b.fee_month) AS fee_month,
         coalesce(r.fee_code, b.fee_code) AS fee_code,
         r.recomputed_fee, b.booked_fee,
         CAST(coalesce(b.booked_fee, 0) - coalesce(r.recomputed_fee, 0) AS DECIMAL(18,2))
           AS difference,
         r.recomputed_once, r.dup_loans, r.dup_rows, r.dup_pos
  FROM v_fee_recomputed r FULL OUTER JOIN v_fee_booked b
    ON b.fee_month = r.fee_month AND b.fee_code = r.fee_code;
"""


#: Helper views that read every loan of every month, in the order they build on each other.
#: On a large book each is worked out once and kept (see :func:`_keep`).
KEPT = ("v_extra", "v_last", "v_disb", "v_std_aum", "v_tranche", "v_mom", "v_moves")
#: What each of them is called on the screen, and its usual share of the time.
TABLES = {
    "v_extra": ("repeated loans", 3),
    "v_last": ("latest month of each loan", 6),
    "v_disb": ("disbursements", 5),
    "v_std_aum": ("Standard AUM", 1),
    "v_tranche": ("tranches", 5),
    "v_moves": ("month on month", 10),
}
#: Those that read the Disbursement register too: loading one leaves the others as they are.
FROM_REGISTER = ("v_disb", "v_tranche")
#: Those that compare two months: empty, and not worked out, with one.
MONTHLY = ("v_mom", "v_moves")
#: The figures of v_moves, which add up over its loans.
MOVED = ("loans", "pos_before", "pos_after", "principal_moved", "disbursed")
#: Portfolio rows from which they are kept: below it, working them out again takes no time.
KEEP_ROWS = 500_000
#: Rows compared at a time when two months of a large book are matched loan by loan.
PART_ROWS = 1_000_000
#: Threads for that work. Each holds its own share of wide rows while it writes: with one per
#: processor (16 is common) they fill the memory limit, and the step starts over with one.
WRITERS = 4


def install(con: duckdb.DuckDBPyConnection, e: Engagement | None = None) -> None:
    """Create the fee-grid macros, the helper views and macros on a catalog connection. With
    the engagement, the views in :data:`KEPT` of a large book are read from its cache, which
    :func:`prepare` makes first where it is missing: leave ``e`` out where they are not used."""
    for stmt in [*macros_sql(), *_VIEWS.split(";")]:
        if stmt.strip():
            con.execute(stmt).fetchall()
    if e is not None:
        for name, path in prepare(e).items():
            _read_kept(con, name, path)


def _read_kept(con: duckdb.DuckDBPyConnection, name: str, path: Path) -> None:
    kept = f"read_parquet({sql_str(str(path))})"
    con.execute(f"CREATE OR REPLACE TEMP VIEW {name} AS SELECT * FROM {kept}").fetchall()


_PREPARING = threading.Lock()


def _kept_files(e: Engagement) -> dict[str, Path]:
    """The cache file of each :data:`KEPT` view; empty for a book small enough without."""
    from bcfee.categories import saved
    from bcfee.storage.manifest import Manifest

    loads = [r for r in Manifest.read(e).current_loads() if r.silver_path]
    if sum(r.rows_silver for r in loads if r.report == "portfolio") < KEEP_ROWS:
        return {}
    paths = {
        rep: sorted(r.silver_path for r in loads if r.report == rep)
        for rep in ("portfolio", "disbursements")
    }
    maps = saved(e)
    of = {
        rep: {k: v for k, v in maps.items() if k.startswith(rep + ".")}
        for rep in ("portfolio", "disbursements")
    }
    made_from = [paths["portfolio"], of["portfolio"], macros_sql()]

    def mark(name: str) -> str:
        # Views build on earlier ones only: one that changes leaves the files before it.
        upto = _VIEWS.index("CREATE OR REPLACE", _VIEWS.index(f"TEMP VIEW {name} AS"))
        register = [paths["disbursements"], of["disbursements"]] if name in FROM_REGISTER else []
        text = json.dumps([*made_from, register, _VIEWS[:upto]], sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    return {name: e.root / "cache" / f"{name}-{mark(name)}.parquet" for name in KEPT}


def prepare(
    e: Engagement, on_progress: Callable[[float, str], None] | None = None
) -> dict[str, Path]:
    """Keep the :data:`KEPT` views of a large book as files in ``cache/``; returns the files.

    The fee queries read the tranches several times over; on crores of loans that repeats a
    sort of the whole book and runs out of memory. The files are named by a fingerprint of
    what they are made from (data files, categories, fee grid, view definitions), so a change
    makes new ones and the old are dropped. The folder can be deleted at any time.

    Making them takes minutes on a full book, so it is done once: at the end of a load, and
    otherwise by whichever screen needs them first while the others wait. It does not open the
    engagement's catalog, which other screens go on using. ``on_progress(share done, stage)``
    is called before each table."""
    files = _kept_files(e)
    if all(p.exists() for p in files.values()):
        return files
    with _PREPARING:
        files = _kept_files(e)
        if all(p.exists() for p in files.values()):
            return files
        from bcfee.storage.catalog import refresh_catalog

        folder = e.root / "cache"
        folder.mkdir(exist_ok=True)
        spill = e.root / ".tmp"
        spill.mkdir(exist_ok=True)
        con = duckdb.connect(config={**limits.config(), "temp_directory": str(spill)})
        try:
            con.execute("SET preserve_insertion_order = false").fetchall()
            refresh_catalog(e, con=con)
            install(con)
            monthly = not all(files[name].exists() for name in MONTHLY)
            to_make = [n for n, p in files.items() if n not in MONTHLY and not p.exists()]
            steps = [*to_make, *(["v_moves"] if monthly else [])]
            size = [TABLES[n][1] for n in steps]

            def say(name: str) -> None:
                if on_progress:
                    i = steps.index(name)
                    on_progress(
                        sum(size[:i]) / sum(size),
                        f"Preparing the fee tables ({i + 1} of {len(steps)}): {TABLES[name][0]}",
                    )

            for name, path in files.items():
                if name in to_make:
                    say(name)
                    _keep(con, name, path)
                    _read_kept(con, name, path)
                elif path.exists():
                    _read_kept(con, name, path)
            if monthly:
                say("v_moves")
                _keep_monthly(con, files, spill)
        finally:
            con.close()
        now = {p.name for p in files.values()}
        for old in folder.glob("v_*.parquet"):
            if old.name not in now:
                try:
                    old.unlink()
                except OSError:  # another screen is still reading it
                    pass
    return files


def _keep_monthly(con: duckdb.DuckDBPyConnection, files: dict[str, Path], spill: Path) -> None:
    """Make the :data:`MONTHLY` files. Matching every loan of two full months at once does
    not fit in memory and spills for many minutes. So the loans are first split into parts,
    each loan's months in the same part, and one part is compared at a time."""
    months = con.execute("SELECT DISTINCT month FROM v_portfolio ORDER BY 1").fetchall()
    if len(months) < 2:
        for name in MONTHLY:
            con.execute(
                f"CREATE OR REPLACE TEMP VIEW _part AS SELECT * FROM {name} LIMIT 0"
            ).fetchall()
            _keep(con, name, files[name], "_part")
        return
    con.execute("CREATE OR REPLACE TEMP TABLE _months AS SELECT * FROM v_months").fetchall()
    con.execute("CREATE OR REPLACE TEMP VIEW v_months AS SELECT * FROM _months").fetchall()
    con.execute("CREATE OR REPLACE TEMP TABLE _tenure AS SELECT * FROM v_tenure").fetchall()
    con.execute("CREATE OR REPLACE TEMP VIEW v_tenure AS SELECT * FROM _tenure").fetchall()
    rows = con.execute("SELECT count(*) FROM v_portfolio").fetchall()[0][0]
    n = rows // PART_ROWS + 1
    folder = spill / f"months-{uuid.uuid4().hex[:8]}"
    try:
        con.execute(f"SET threads = {min(WRITERS, int(limits.THREADS))}").fetchall()
        con.execute("SET partitioned_write_flush_threshold = 20000").fetchall()
        con.execute(
            f"COPY (SELECT *, hash(lan) % {n} AS _part FROM v_loan_rows) "
            f"TO {sql_str(str(folder))} (FORMAT parquet, PARTITION_BY (_part))"
        ).fetchall()
        made: dict[str, list[str]] = {name: [] for name in MONTHLY}
        for part in sorted(folder.glob("_part=*")):
            src = f"read_parquet({sql_str(str(part / '*.parquet'))}, hive_partitioning=false)"
            con.execute(
                f"CREATE OR REPLACE TEMP VIEW v_loan_rows AS SELECT * FROM {src}"
            ).fetchall()
            for name in MONTHLY:
                out = folder / f"{name}-{part.name}.parquet"
                _keep(con, name, out)
                made[name].append(sql_str(str(out)))
            for f in part.glob("*.parquet"):
                f.unlink()
        for name in MONTHLY:
            src = f"SELECT * FROM read_parquet([{', '.join(made[name])}])"
            if name == "v_moves":  # a branch's loans are in every part: add them up
                kinds = con.execute(f"DESCRIBE {src}").fetchall()
                what = [
                    f"CAST(sum({c}) AS {kind}) AS {c}"
                    if c in MOVED
                    else f"any_value({c}) AS {c}"
                    if c == "state"
                    else c
                    for c, kind, *_ in kinds
                ]
                src = src.replace("*", ", ".join(what), 1) + " GROUP BY ALL"
            con.execute(f"CREATE OR REPLACE TEMP VIEW _part AS {src}").fetchall()
            _keep(con, name, files[name], "_part")
    finally:
        con.execute(f"SET threads = {int(limits.THREADS)}").fetchall()
        shutil.rmtree(folder, ignore_errors=True)


def _keep(con: duckdb.DuckDBPyConnection, name: str, path: Path, view: str = "") -> None:
    tmp = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    copy = (
        f"COPY (SELECT * FROM {view or name}) TO {sql_str(str(tmp))} "
        "(FORMAT parquet, ROW_GROUP_SIZE 60000)"
    )
    try:
        try:
            con.execute(copy).fetchall()
        except duckdb.OutOfMemoryException:  # each thread holds its own share: use one
            before = con.execute("SELECT current_setting('threads')").fetchall()[0][0]
            con.execute("SET threads = 1").fetchall()
            con.execute(copy).fetchall()
            con.execute(f"SET threads = {int(before)}").fetchall()
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
