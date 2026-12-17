-- RFR-04 Customer count roll-forward by quarter: opening + new - closed = closing customers
-- (Customer Master), and the customer count agreed to distinct CUSTOMER_ID in the portfolio
-- file at each quarter end.
-- requires: customer_master, portfolio
-- population: SELECT count(DISTINCT month) FROM v_customer_m
-- param tolerance_pct = 1
WITH qe AS (
  SELECT month FROM v_months WHERE month(month) IN (3, 6, 9, 12)
    AND month BETWEEN {{fy_start}} AND last_day({{fy_end}})),
cm AS (
  SELECT month, count(DISTINCT customer_id) FILTER (WHERE coalesce(customer_status, 'ACTIVE') <> 'CLOSED') AS customers
  FROM v_customer_m GROUP BY ALL),
pf AS (SELECT month, count(DISTINCT customer_id) AS customers FROM v_portfolio GROUP BY ALL)
SELECT CAST(q.month AS VARCHAR) AS entity_id, 'quarter' AS entity_type, q.month AS as_on_date,
       pf.customers AS expected, cm.customers AS actual, cm.customers - pf.customers AS difference,
       round(100.0 * (cm.customers - pf.customers) / nullif(pf.customers, 0), 2) AS difference_pct,
       'Customer Master count differs from borrowers in the portfolio by more than '
         || {{tolerance_pct}} || '%' AS reason,
       CASE WHEN cm.customers > pf.customers THEN 'High' ELSE 'Medium' END AS severity
FROM qe q JOIN cm ON cm.month = q.month JOIN pf ON pf.month = q.month
WHERE abs(cm.customers - pf.customers) > pf.customers * {{tolerance_pct}} / 100
