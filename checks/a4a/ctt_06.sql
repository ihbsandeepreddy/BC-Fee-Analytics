-- CTT-06 Movement in disbursements.
-- requires: portfolio
-- population: SELECT count(DISTINCT branch_code) FROM v_disb
-- param limit_pct = 25
-- param limit_amount = 1000000
WITH l AS (SELECT max(month) AS last_month FROM v_months),
d AS (
  SELECT branch_code, tranche AS month, count(*) AS loans, sum(disbursement_amount) AS amount
  FROM v_disb WHERE branch_code IS NOT NULL AND tranche BETWEEN last_day({{fy_start}} - INTERVAL 1 MONTH) AND least({{fy_end}}, (SELECT last_month FROM l)) GROUP BY ALL),
x AS (
  SELECT coalesce(c.branch_code, p.branch_code) AS branch_code, coalesce(c.month, last_day(p.month + INTERVAL 1 DAY)) AS month,
         coalesce(c.loans, 0) AS loans, coalesce(p.loans, 0) AS loans_before, coalesce(c.amount, 0) AS amount, coalesce(p.amount, 0) AS before
  FROM d c FULL OUTER JOIN d p ON p.branch_code = c.branch_code AND last_day(p.month + INTERVAL 1 DAY) = c.month)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, loans, loans_before,
       round(amount / nullif(loans, 0), 0) AS average_loan, before AS expected, amount AS actual, amount - before AS difference, abs(amount - before) AS amount_at_risk,
       CASE WHEN loans = 0 THEN 'lending stopped' WHEN amount > before THEN 'disbursements rose sharply' ELSE 'disbursements fell sharply' END AS reason,
       CASE WHEN amount > 2 * before AND before > 0 THEN 'Medium' ELSE 'Low' END AS severity
FROM x WHERE month BETWEEN {{fy_start}} AND least({{fy_end}}, (SELECT last_month FROM l)) AND before > 0
  AND abs(amount - before) > greatest({{limit_amount}}, before * {{limit_pct}} / 100)
