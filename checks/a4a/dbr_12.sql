-- DBR-12 New loan to a customer with a written-off or sold loan.
-- requires: portfolio
-- needs: portfolio.customer_id, portfolio.product_category_new
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param cooling_months = 12
WITH w AS (
  SELECT customer_id, lan, pool, closing_pos, pool_month FROM (
    SELECT customer_id, lan, product_category_new AS pool, closing_pos FROM v_portfolio
    WHERE NOT is_live AND coalesce(book_status, 'WRITTEN_OFF') <> 'CLOSED' AND customer_id IS NOT NULL AND month = (SELECT max(month) FROM v_months))
  LEFT JOIN (  -- the month of each pool is read from its name once
    SELECT pool, last_day(try_strptime('01' || regexp_extract(pool, '([A-Za-z]{3})[-_ ]?(\d{2})$', 1)
                  || regexp_extract(pool, '([A-Za-z]{3})[-_ ]?(\d{2})$', 2), '%d%b%y')::DATE) AS pool_month
    FROM (SELECT DISTINCT product_category_new AS pool FROM v_portfolio WHERE product_category_new IS NOT NULL)) USING (pool)),
n AS (
  SELECT lan, customer_id, branch_code, product_type, month, disbursement_date, disbursement_amount, closing_pos, _load_id, _row_no FROM v_portfolio
  WHERE is_live AND customer_id IS NOT NULL AND disbursement_date BETWEEN {{fy_start}} AND {{fy_end}} AND month = (SELECT max(month) FROM v_months))
SELECT n.lan AS entity_id, 'lan' AS entity_type, n.lan, n.customer_id, n.branch_code, n.product_type, n.month AS as_on_date, n.disbursement_date, n.disbursement_amount,
       w.lan AS old_loan, w.pool AS old_loan_pool, w.closing_pos AS old_loan_pos, {{cooling_months}} AS expected, mdiff(w.pool_month, n.disbursement_date) AS actual, n.closing_pos AS amount_at_risk,
       CASE WHEN w.pool_month IS NULL THEN 'customer has a written-off or sold loan; its month is not known'
            WHEN mdiff(w.pool_month, n.disbursement_date) < {{cooling_months}} THEN 'new loan inside the cooling period after a write-off or sale'
            ELSE 'new loan to a customer with an older written-off or sold loan' END AS reason,
       CASE WHEN w.pool_month IS NULL THEN 'Medium' WHEN mdiff(w.pool_month, n.disbursement_date) < {{cooling_months}} THEN 'High' ELSE 'Low' END AS severity,
       n._load_id AS source_load_id, n._row_no AS source_row_no
FROM n JOIN w ON w.customer_id = n.customer_id AND w.lan <> n.lan WHERE w.pool_month IS NULL OR n.disbursement_date > w.pool_month
QUALIFY row_number() OVER (PARTITION BY n.lan ORDER BY w.pool_month DESC NULLS LAST, w.lan) = 1
