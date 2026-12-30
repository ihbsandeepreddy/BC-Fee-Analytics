-- NPA-14 NPA back to Standard with arrears.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_dpd AS dpd_last_month, dpd,
       'arrears nil' AS expected, coalesce(drs_pos, 0) + coalesce(drs_int, 0) AS actual, closing_pos AS amount_at_risk,
       'NPA loan counted as Standard while arrears remain' AS reason, 'High' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live AND p_dpd > 90 AND coalesce(dpd, 0) <= 90 AND closing_pos > 0
  AND (dpd > 0 OR coalesce(drs_pos, 0) + coalesce(drs_int, 0) > {{limit_amount}})
