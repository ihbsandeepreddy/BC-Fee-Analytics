-- DTL-07 Write-off and sale pools against the loan's dates: the month in the label of
-- PRODUCT_CATEGORY_NEW (Writeoff_Sep25) compared with the disbursement date (one line per loan)
-- and with the DPD the loan had then (one line per pool).
-- requires: portfolio
-- needs: portfolio.product_category_new
-- population: SELECT count(*) FROM v_portfolio WHERE NOT is_live
WITH k AS (
  SELECT product_category_new AS pool,
         last_day(try_strptime('01' || regexp_extract(product_category_new, '([A-Za-z]{3})[-_ ]?(\d{2})$', 1)
                  || regexp_extract(product_category_new, '([A-Za-z]{3})[-_ ]?(\d{2})$', 2), '%d%b%y')::DATE) AS pool_month
  FROM (SELECT DISTINCT product_category_new FROM v_portfolio)),
x AS (
  SELECT p.*, k.pool_month, dpd - days(k.pool_month, month) AS dpd_then
  FROM v_portfolio p JOIN k ON k.pool = p.product_category_new WHERE k.pool_month IS NOT NULL AND NOT is_live)
SELECT * FROM (
  SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, product_category_new AS pool,
         CAST(pool_month AS VARCHAR) AS expected, CAST(disbursement_date AS VARCHAR) AS actual, closing_pos AS amount_at_risk,
         'disbursed after the month it was written off or sold' AS reason, 'High' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
  FROM x WHERE disbursement_date > pool_month
  QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1)
UNION ALL
SELECT CAST(month AS VARCHAR) || '|' || product_category_new, 'segment', NULL, NULL, NULL, NULL, month, product_category_new, '0',
       CAST(count(*) AS VARCHAR), sum(closing_pos), 'loans at 90 DPD or less in the month they were written off or sold', 'Medium', NULL, NULL
FROM x WHERE dpd_then BETWEEN 0 AND 90 GROUP BY month, product_category_new
