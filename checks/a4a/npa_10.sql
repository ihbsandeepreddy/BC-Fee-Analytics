-- NPA-10 Loans bunched just below 90 DPD, by branch and month: loans at 84 to 90 DPD against
-- loans at 91 to 97 DPD.
-- requires: portfolio
-- needs: portfolio.dpd
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio WHERE is_live
-- param ratio = 2
-- param min_loans = 10
WITH b AS (
  SELECT branch_code, month, count(*) FILTER (WHERE dpd <= 90) AS below, count(*) FILTER (WHERE dpd > 90) AS above,
         sum(closing_pos * base_rate_pct(product_type) / 100 / 12) FILTER (WHERE dpd <= 90) AS fee
  FROM v_portfolio WHERE is_live AND dpd BETWEEN 84 AND 97 AND closing_pos > 0 GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date,
       above AS expected, below AS actual, below - above AS difference, fee AS amount_at_risk,
       below || ' loans at 84 to 90 DPD against ' || above || ' at 91 to 97' AS reason, 'Medium' AS severity
FROM b WHERE below >= {{min_loans}} AND below > {{ratio}} * above
