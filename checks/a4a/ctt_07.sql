-- CTT-07 Movement in 90+DPD %.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd
-- population: SELECT count(DISTINCT branch_code) FROM v_moves
-- param limit_points = 1
-- param min_loans = 100
WITH b AS (
  SELECT branch_code, month, prev_month, sum(loans) FILTER (WHERE moved_to LIKE 'DPD%') AS loans,
         sum(pos_after) FILTER (WHERE moved_to = 'DPD above 90') AS npa,
         100.0 * coalesce(sum(pos_after) FILTER (WHERE moved_to = 'DPD above 90'), 0) / nullif(sum(pos_after) FILTER (WHERE moved_to LIKE 'DPD%'), 0) AS pct,
         100.0 * coalesce(sum(pos_before) FILTER (WHERE moved_from = 'DPD above 90'), 0) / nullif(sum(pos_before) FILTER (WHERE moved_from LIKE 'DPD%'), 0) AS pct_before,
         sum(pos_after) FILTER (WHERE moved_to LIKE 'DPD%') AS pos
  FROM v_moves GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, prev_month AS compared_with, loans, round(pct_before, 2) AS expected, round(pct, 2) AS actual, round(pct - pct_before, 2) AS difference,
       round(abs(pct - pct_before) / 100 * pos, 2) AS amount_at_risk,
       CASE WHEN pct > pct_before THEN '90+ DPD % got worse' ELSE '90+ DPD % improved' END AS reason, 'Medium' AS severity
FROM b WHERE loans >= {{min_loans}} AND abs(pct - pct_before) > {{limit_points}}
