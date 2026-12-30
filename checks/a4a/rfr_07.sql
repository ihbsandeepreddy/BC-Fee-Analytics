-- RFR-07 Loans that left and came back.
-- requires: portfolio
-- months: 3
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, dpd,
       'in every file' AS expected, 'missing last month' AS actual, closing_pos AS amount_at_risk,
       'loan was missing last month and is back' AS reason, CASE WHEN dpd > 90 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom x WHERE is_here AND NOT was_here
  AND EXISTS (SELECT 1 FROM v_portfolio o WHERE o.lan = x.lan AND o.month < x.prev_month)
