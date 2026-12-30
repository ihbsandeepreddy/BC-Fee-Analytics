-- ATC-15 Principal outstanding went up.
-- requires: portfolio
-- months: 2
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, principal_moved,
       p_closing_pos AS expected, closing_pos AS actual, closing_pos - p_closing_pos AS difference, closing_pos - p_closing_pos AS amount_at_risk,
       'principal outstanding went up' AS reason, CASE WHEN principal_moved < 0 THEN 'Medium' ELSE 'High' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live AND closing_pos - p_closing_pos > {{limit_amount}}
