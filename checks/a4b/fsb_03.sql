-- FSB-03 Quarter-end DPD window dressing: loans whose DPD went down at a quarter end with no
-- cash in the month, and went back up the month after.
-- requires: portfolio, collections
-- population: SELECT count(*) FROM v_portfolio WHERE month(month) IN (3, 6, 9, 12)
WITH p AS (
  SELECT lan, month, dpd, branch_code, closing_pos, asset_class,
         lag(dpd) OVER w AS prev_dpd, lead(dpd) OVER w AS next_dpd
  FROM v_portfolio WINDOW w AS (PARTITION BY lan ORDER BY month))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, month AS as_on_date,
       prev_dpd AS expected, dpd AS actual, next_dpd AS dpd_next_month, closing_pos AS amount_at_risk,
       'DPD fell at the quarter end with no cash (' || prev_dpd || ' -> ' || dpd || ' -> ' || next_dpd || ')' AS reason,
       CASE WHEN prev_dpd > 90 THEN 'High' ELSE 'Medium' END AS severity
FROM p
WHERE month(month) IN (3, 6, 9, 12) AND dpd < prev_dpd AND next_dpd > dpd
  AND NOT EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = p.lan AND c.month = p.month AND NOT c.is_reversed)
