-- NPA-12 Branches with an unusual 90+DPD % of the live book at the latest month.
-- requires: portfolio
-- needs: portfolio.dpd
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio WHERE is_live
-- param sd_limit = 3
-- param min_loans = 100
-- param clean_loans = 500
WITH b AS (
  SELECT branch_code, any_value(branch_name) AS branch_name, any_value(state) AS state, max(month) AS month, count(*) AS loans, sum(closing_pos) AS pos,
         count(*) FILTER (WHERE dpd > 0) AS overdue, sum(closing_pos) FILTER (WHERE dpd > 90) AS npa,
         100.0 * coalesce(sum(closing_pos) FILTER (WHERE dpd > 90), 0) / nullif(sum(closing_pos), 0) AS pct
  FROM v_portfolio WHERE is_live AND closing_pos > 0 AND month = (SELECT max(month) FROM v_portfolio) GROUP BY branch_code),
s AS (SELECT avg(pct) AS mu, stddev_samp(pct) AS sd FROM b WHERE loans >= {{min_loans}})
SELECT branch_code AS entity_id, 'branch' AS entity_type, branch_code, branch_name, state, month AS as_on_date, loans, pos AS closing_pos, overdue AS overdue_loans,
       round(mu, 2) AS expected, round(pct, 2) AS actual, round(pct - mu, 2) AS difference, npa AS amount_at_risk,
       CASE WHEN overdue = 0 THEN 'large branch with no overdue loan' ELSE '90+ DPD % far above the other branches' END AS reason,
       CASE WHEN overdue = 0 THEN 'High' ELSE 'Medium' END AS severity
FROM b, s WHERE (loans >= {{min_loans}} AND sd > 0 AND pct > mu + {{sd_limit}} * sd) OR (loans >= {{clean_loans}} AND overdue = 0)
