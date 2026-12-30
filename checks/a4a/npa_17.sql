-- NPA-17 Highest DPD went down.
-- requires: portfolio
-- months: 2
-- needs: portfolio.max_dpd
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, dpd,
       p_max_dpd AS expected, max_dpd AS actual, closing_pos AS amount_at_risk,
       'highest DPD went down' AS reason, CASE WHEN p_max_dpd > 90 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND max_dpd < p_max_dpd
