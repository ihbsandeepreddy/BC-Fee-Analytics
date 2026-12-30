-- DBR-14 One customer with loans in several branches.
-- requires: portfolio
-- needs: portfolio.customer_id
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
WITH b AS (
  SELECT customer_id, lan, branch_code, state, month, closing_pos FROM v_portfolio
  WHERE is_live AND closing_pos > 0 AND customer_id IS NOT NULL AND month = (SELECT max(month) FROM v_months)),
k AS (SELECT customer_id FROM b GROUP BY customer_id HAVING min(branch_code) <> max(branch_code))
SELECT 'customer|' || customer_id AS entity_id, 'customer' AS entity_type, customer_id, month AS as_on_date, string_agg(DISTINCT branch_code, ',' ORDER BY branch_code) AS branches,
       count(*) AS loans, string_agg(lan, ',' ORDER BY lan) AS lans, 1 AS expected, count(DISTINCT branch_code) AS actual, sum(closing_pos) AS amount_at_risk,
       CASE WHEN count(DISTINCT state) > 1 THEN 'live loans in more than one state' ELSE 'live loans in more than one branch' END AS reason,
       CASE WHEN count(DISTINCT state) > 1 THEN 'High' ELSE 'Low' END AS severity
FROM b SEMI JOIN k USING (customer_id) GROUP BY customer_id, month
