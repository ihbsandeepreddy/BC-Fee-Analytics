-- DBR-09 New loan while another loan of the same customer was overdue: the other loan's DPD on the
-- day of the new loan is its DPD at the latest month less the days since.
-- requires: portfolio
-- needs: portfolio.customer_id, portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio WHERE is_live AND disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param min_dpd = 30
WITH n AS (
  SELECT lan, customer_id, branch_code, product_type, month, disbursement_date, disbursement_amount, closing_pos, _load_id, _row_no
  FROM v_portfolio
  WHERE is_live AND customer_id IS NOT NULL AND disbursement_date BETWEEN {{fy_start}} AND {{fy_end}} AND month = (SELECT max(month) FROM v_portfolio)),
o AS (
  SELECT customer_id, lan, dpd, is_live, disbursement_date, closing_pos
  FROM v_portfolio
  WHERE customer_id IS NOT NULL AND dpd > {{min_dpd}} AND closing_pos > 0 AND month = (SELECT max(month) FROM v_portfolio))
SELECT n.lan AS entity_id, 'lan' AS entity_type, n.lan, n.customer_id, n.branch_code, n.product_type, n.month AS as_on_date, n.disbursement_date,
       n.disbursement_amount, o.lan AS other_loan, o.closing_pos AS other_loan_pos, CASE WHEN o.is_live THEN 'LIVE' ELSE 'WRITTEN OFF OR SOLD' END AS other_loan_status,
       {{min_dpd}} AS expected, o.dpd - days(n.disbursement_date, n.month) AS actual, n.closing_pos AS amount_at_risk,
       'new loan while another loan of the customer was overdue' AS reason,
       CASE WHEN o.dpd - days(n.disbursement_date, n.month) > 90 THEN 'High' ELSE 'Medium' END AS severity,
       n._load_id AS source_load_id, n._row_no AS source_row_no
FROM n JOIN o ON o.customer_id = n.customer_id AND o.lan <> n.lan AND o.disbursement_date < n.disbursement_date
WHERE o.dpd - days(n.disbursement_date, n.month) > {{min_dpd}}
QUALIFY row_number() OVER (PARTITION BY n.lan ORDER BY o.dpd DESC, o.lan) = 1
