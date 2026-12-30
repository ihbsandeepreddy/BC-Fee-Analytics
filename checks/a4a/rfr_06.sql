-- RFR-06 Old loans that appear for the first time.
-- requires: portfolio
-- months: 2
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with,
       prev_month AS expected, disbursement_date AS actual, closing_pos AS amount_at_risk,
       'loan disbursed earlier appears for the first time' AS reason, CASE WHEN days(disbursement_date, prev_month) > 31 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom x WHERE is_here AND NOT was_here AND is_live AND disbursement_date <= prev_month
  AND NOT EXISTS (SELECT 1 FROM v_portfolio o WHERE o.lan = x.lan AND o.month < x.month)
