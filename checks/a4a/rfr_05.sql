-- RFR-05 Loans that left the file.
-- requires: portfolio
-- months: 2
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_dpd AS dpd_last_month, disbursement_date, p_maturity_date AS maturity_date,
       'in the file' AS expected, 'missing' AS actual, p_closing_pos AS amount_at_risk,
       CASE WHEN p_dpd > 90 THEN 'loan above 90 DPD left the file'
            WHEN disbursement_date > last_day(prev_month - INTERVAL 1 MONTH) THEN 'disbursed last month and gone this month (cancelled after the month end?)'
            WHEN p_dpd > 0 THEN 'overdue loan left the file' ELSE 'loan with principal due left the file' END AS reason, CASE WHEN p_dpd > 90 OR disbursement_date > last_day(prev_month - INTERVAL 1 MONTH) THEN 'High' WHEN p_dpd > 0 THEN 'Medium' ELSE 'Low' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE was_here AND NOT is_here AND p_is_live AND p_closing_pos > {{limit_amount}}
  AND NOT (coalesce(p_dpd, 0) = 0 AND coalesce(p_maturity_date, DATE '9999-12-31') <= month)
