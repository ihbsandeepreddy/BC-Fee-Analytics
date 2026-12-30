-- NPA-02 Cures without cash: loans whose DPD went down from the previous month with no
-- receipt in the month and no reschedule / restructure. Branches where more than 5% of cures
-- have no cash are flagged too.
-- requires: portfolio, collections
-- partial: loan_events
-- population: SELECT count(*) FROM v_portfolio
-- param branch_share_pct = 5
-- param min_cures = 10
WITH p AS (
  SELECT lan, month, dpd, branch_code, closing_pos, product_type,
         lag(dpd) OVER (PARTITION BY lan ORDER BY month) AS prev_dpd,
         lag(month) OVER (PARTITION BY lan ORDER BY month) AS prev_month
  FROM v_portfolio),
cure AS (
  SELECT p.*,
         EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = p.lan AND c.month = p.month
                 AND NOT c.is_reversed AND c.collection_amount > 0) AS has_cash,
         EXISTS (SELECT 1 FROM v_events e WHERE e.lan = p.lan AND e.month = p.month
                 AND e.event_type IN ('RESCHEDULE', 'RESTRUCTURE')) AS has_event
  FROM p WHERE prev_dpd IS NOT NULL AND dpd < prev_dpd
    AND prev_month = (SELECT prev_month FROM v_months m WHERE m.month = p.month)),
br AS (
  SELECT branch_code, count(*) AS cures, count(*) FILTER (WHERE NOT has_cash AND NOT has_event) AS no_cash
  FROM cure GROUP BY ALL)
SELECT lan || '|' || CAST(month AS VARCHAR) AS entity_id, 'lan' AS entity_type, lan, branch_code,
       month AS as_on_date, prev_dpd AS expected, dpd AS actual, dpd - prev_dpd AS difference,
       closing_pos * base_rate_pct(product_type) / 100 / 12 AS amount_at_risk,
       'DPD fell from ' || prev_dpd || ' to ' || dpd || ' with no receipt and no reschedule' AS reason,
       CASE WHEN prev_dpd > 90 AND dpd <= 90 THEN 'High' ELSE 'Medium' END AS severity
FROM cure WHERE NOT has_cash AND NOT has_event
UNION ALL
SELECT branch_code, 'branch', NULL, branch_code, NULL, {{branch_share_pct}} || '%',
       round(100.0 * no_cash / cures, 1) || '%', NULL, NULL,
       'more than ' || {{branch_share_pct}} || '% of the branch''s cures have no cash', 'High'
FROM br WHERE cures >= {{min_cures}} AND 100.0 * no_cash / cures > {{branch_share_pct}}
