-- DBR-10 Old overdue loan closed as a new loan is given.
-- requires: portfolio
-- months: 2
-- needs: portfolio.customer_id, portfolio.dpd
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT o.lan AS entity_id, 'lan' AS entity_type, o.lan, o.customer_id, o.branch_code, o.product_type, o.month AS as_on_date, o.prev_month AS compared_with,
       o.p_dpd AS dpd_last_month, o.p_closing_pos AS old_loan_pos, n.lan AS new_loan, n.disbursement_date AS new_loan_date, n.disbursement_amount AS new_loan_amount,
       o.p_closing_pos AS expected, n.disbursement_amount AS actual, least(o.p_closing_pos, n.disbursement_amount) AS amount_at_risk,
       'overdue loan closed in the month the customer got a new loan' AS reason, CASE WHEN o.p_dpd > 30 THEN 'High' ELSE 'Medium' END AS severity,
       o._load_id AS source_load_id, o._row_no AS source_row_no
FROM v_mom o JOIN v_mom n ON n.customer_id = o.customer_id AND n.month = o.month AND n.lan <> o.lan
WHERE o.was_here AND o.p_is_live AND o.p_dpd > 0 AND o.p_closing_pos > 0
  AND (NOT o.is_here OR o.closing_pos <= 0 OR o.bucket = 'Closed')
  AND n.is_here AND NOT n.was_here AND n.disbursement_date > n.prev_month
QUALIFY row_number() OVER (PARTITION BY o.lan, o.month ORDER BY n.disbursement_date, n.lan) = 1
