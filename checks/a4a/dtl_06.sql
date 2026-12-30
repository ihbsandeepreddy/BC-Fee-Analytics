-- DTL-06 Loans disbursed on Sundays and holidays of the settings, in the financial year. Each loan
-- is listed; Medium when such days are more than max_share_pct of the branch's loans.
-- requires: portfolio
-- needs: portfolio.disbursement_date
-- population: SELECT count(*) FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param max_share_pct = 5
WITH d AS (
  SELECT *, dayofweek(disbursement_date) = 0 AS sunday, list_contains({{holidays}}, disbursement_date) AS holiday
  FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}),
b AS (
  SELECT branch_code, count(*) AS n, count(*) FILTER (WHERE sunday OR holiday) AS n_odd FROM d GROUP BY ALL)
SELECT d.lan AS entity_id, 'lan' AS entity_type, d.lan, d.customer_id, d.branch_code, d.product_type, last_day(d.disbursement_date) AS as_on_date,
       d.disbursement_date, d.disbursement_amount AS amount_at_risk, b.n AS branch_loans, b.n_odd AS branch_loans_on_such_days,
       round(100.0 * b.n_odd / b.n, 2) AS branch_share_pct,
       CASE WHEN sunday THEN 'disbursed on a Sunday' ELSE 'disbursed on a bank holiday' END AS reason,
       CASE WHEN 100.0 * b.n_odd / b.n > {{max_share_pct}} THEN 'Medium' ELSE 'Low' END AS severity
FROM d JOIN b ON b.branch_code IS NOT DISTINCT FROM d.branch_code WHERE sunday OR holiday
