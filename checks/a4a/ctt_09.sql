-- CTT-09 Principal collected against opening principal.
-- requires: portfolio
-- months: 3
-- needs: portfolio.principal_paid
-- population: SELECT count(DISTINCT branch_code) FROM v_moves
-- param limit_pct = 50
-- param limit_amount = 100000
WITH b AS (
  SELECT branch_code, month, prev_month, sum(principal_moved) AS collected, sum(pos_before) AS opening,
         100.0 * sum(principal_moved) / nullif(sum(pos_before), 0) / any_value(days(prev_month, month)) * 30 AS pct
  FROM v_moves WHERE moved_from LIKE 'DPD%' GROUP BY ALL),
x AS (SELECT *, avg(pct) OVER (PARTITION BY branch_code ORDER BY month ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS usual FROM b)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, prev_month AS compared_with, collected, opening, round(usual, 2) AS expected, round(pct, 2) AS actual, round(pct - usual, 2) AS difference,
       round(abs(pct - usual) / 100 * opening, 2) AS amount_at_risk,
       CASE WHEN pct > usual THEN 'collected far more than usual' ELSE 'collected far less than usual' END AS reason, 'Medium' AS severity
FROM x WHERE usual > 0 AND abs(pct - usual) > usual * {{limit_pct}} / 100 AND abs(pct - usual) / 100 * opening > {{limit_amount}}
