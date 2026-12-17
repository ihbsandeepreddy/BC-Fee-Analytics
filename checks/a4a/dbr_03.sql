-- DBR-03 Products bundled with the loan: accounts, insurance and scheme enrolments within 7
-- days of a new loan, by branch, and how many were cancelled, closed or reversed within 90
-- days.
-- requires: disbursements
-- population: SELECT count(*) FROM silver_disbursements WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param window_days = 7
-- param bundle_pct = 90
-- param exit_pct = 5
-- param min_products = 10
WITH loans AS (
  SELECT lan, customer_id, branch_code, disbursement_date FROM silver_disbursements
  WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}),
prods AS (
  SELECT customer_id, NULL AS lan, account_opening_date AS d,
         date_diff('day', account_opening_date, account_closure_date) <= 90 AS early
  FROM silver_accounts_opened
  UNION ALL SELECT customer_id, lan, insurance_date,
         date_diff('day', insurance_date, policy_cancellation_date) <= 90 FROM silver_insurance
  UNION ALL SELECT customer_id, NULL, scheme_date, coalesce(reversal_flag, FALSE) FROM silver_scheme_enrolments),
b AS (
  SELECT l.lan, l.branch_code, count(p.d) AS n_products, count(p.d) FILTER (WHERE p.early) AS n_early
  FROM loans l LEFT JOIN prods p
    ON (p.customer_id = l.customer_id OR p.lan = l.lan)
   AND p.d BETWEEN l.disbursement_date AND l.disbursement_date + INTERVAL ({{window_days}}) DAY
  GROUP BY ALL),
br AS (
  SELECT branch_code, count(*) AS loans, count(*) FILTER (WHERE n_products > 0) AS bundled,
         sum(n_products) AS products, sum(n_early) AS early
  FROM b GROUP BY ALL)
SELECT branch_code AS entity_id, 'branch' AS entity_type, branch_code, loans,
       round(100.0 * bundled / loans, 1) AS bundling_pct, products, early AS exits_within_90_days,
       round(100.0 * early / nullif(products, 0), 1) AS actual, {{exit_pct}} AS expected,
       CASE WHEN 100.0 * early / nullif(products, 0) > {{exit_pct}}
            THEN 'products cancelled, closed or reversed within 90 days above ' || {{exit_pct}} || '%'
            ELSE 'nearly every loan carries another product' END AS reason,
       CASE WHEN 100.0 * early / nullif(products, 0) > {{exit_pct}} THEN 'High' ELSE 'Medium' END AS severity
FROM br
WHERE products >= {{min_products}}
  AND (100.0 * early / products > {{exit_pct}} OR 100.0 * bundled / loans >= {{bundle_pct}})
