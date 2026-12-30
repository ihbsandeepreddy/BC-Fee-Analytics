-- NPA-10 Loans bunched just below 30, 60 or 90 DPD, by branch and month: loans in the last week
-- up to the limit against loans in the week after it.
-- requires: portfolio
-- needs: portfolio.dpd
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio WHERE is_live
-- param ratio = 2
-- param min_loans = 10
WITH b AS (
  SELECT branch_code, month, cut, count(*) FILTER (WHERE dpd <= cut) AS below, count(*) FILTER (WHERE dpd > cut) AS above,
         sum(closing_pos * base_rate_pct(product_type) / 100 / 12) FILTER (WHERE dpd <= cut) AS fee
  FROM (SELECT * FROM v_portfolio WHERE is_live AND dpd BETWEEN 24 AND 97 AND closing_pos > 0)
  JOIN (VALUES (30), (60), (90)) c(cut) ON dpd BETWEEN cut - 6 AND cut + 7 GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) || CASE WHEN cut < 90 THEN '|' || cut ELSE '' END AS entity_id, 'branch' AS entity_type, branch_code,
       month AS as_on_date, cut AS dpd_limit, above AS expected, below AS actual, below - above AS difference, fee AS amount_at_risk,
       below || ' loans in the week up to ' || cut || ' DPD against ' || above || ' in the week after' AS reason,
       CASE WHEN cut = 90 THEN 'Medium' ELSE 'Low' END AS severity
FROM b WHERE below >= {{min_loans}} AND below > {{ratio}} * above
