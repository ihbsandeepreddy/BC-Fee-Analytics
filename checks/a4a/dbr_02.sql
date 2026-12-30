-- DBR-02 Disbursement bursts: share of each branch's month disbursed in its last 3 days, and
-- the first-instalment payment rate of those loans against the rest (needs the Collections file).
-- Reads the disbursement register, or the Portfolio file where there is none.
-- requires: disbursements|portfolio
-- partial: collections
-- population: SELECT count(*) FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param last_days = 3
-- param max_share_pct = 40
-- param min_loans = 5
WITH d AS (
  SELECT lan, branch_code, last_day(disbursement_date) AS month, disbursement_amount,
         day(disbursement_date) > day(last_day(disbursement_date)) - {{last_days}} AS late,
         EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = d0.lan AND NOT c.is_reversed
                 AND c.receipt_date <= d0.disbursement_date + INTERVAL 45 DAY) AS first_paid
  FROM v_disb d0 WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}),
b AS (
  SELECT branch_code, month, count(*) AS n, count(*) FILTER (WHERE late) AS n_late,
         sum(disbursement_amount) AS amt, sum(disbursement_amount) FILTER (WHERE late) AS amt_late,
         CASE WHEN EXISTS (SELECT 1 FROM silver_collections)
              THEN count(*) FILTER (WHERE late AND NOT first_paid) END AS late_unpaid
  FROM d GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code,
       month AS as_on_date, {{max_share_pct}} AS expected, round(100.0 * amt_late / amt, 1) AS actual,
       n_late AS loans_in_last_days, late_unpaid AS no_first_instalment, amt_late AS amount_at_risk,
       round(100.0 * amt_late / amt) || '% of the month disbursed in the last ' || {{last_days}} || ' days' AS reason,
       CASE WHEN late_unpaid > 0 THEN 'High' ELSE 'Medium' END AS severity
FROM b WHERE n_late >= {{min_loans}} AND 100.0 * amt_late / amt > {{max_share_pct}}
