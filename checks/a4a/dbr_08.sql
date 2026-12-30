-- DBR-08 New loans that stopped paying at once: live loans up to max_months old, overdue, with
-- nothing repaid or with DPD reaching back to the first grace_days after disbursement.
-- requires: portfolio
-- needs: portfolio.dpd, portfolio.disbursement_date
-- population: SELECT count(*) FROM v_portfolio WHERE is_live AND mdiff(disbursement_date, month) <= 12
-- param max_months = 12
-- param min_days = 45
-- param grace_days = 31
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, disbursement_date,
       disbursement_amount, principal_paid, days(disbursement_date, month) AS expected, dpd AS actual, closing_pos AS amount_at_risk,
       CASE WHEN principal_paid <= 0 THEN 'no principal ever repaid' ELSE 'overdue since the first instalments' END AS reason,
       CASE WHEN principal_paid <= 0 OR dpd > 90 THEN 'High' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM v_portfolio
WHERE is_live AND closing_pos > 0 AND dpd > 0 AND mdiff(disbursement_date, month) <= {{max_months}}
  AND days(disbursement_date, month) > {{min_days}}
  AND (principal_paid <= 0 OR dpd >= days(disbursement_date, month) - {{grace_days}})
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
