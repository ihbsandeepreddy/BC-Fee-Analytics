-- NPA-16 DPD falls at the quarter end, then returns.
-- requires: portfolio
-- months: 3
-- needs: portfolio.dpd
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_dpd AS dpd_month_before, dpd AS dpd_quarter_end, next_dpd AS dpd_month_after,
       p_dpd AS expected, dpd AS actual, closing_pos AS amount_at_risk,
       'DPD was lower only at the quarter end' AS reason, CASE WHEN p_dpd > 90 AND coalesce(dpd, 0) <= 90 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM (
  SELECT x.*, n.dpd AS next_dpd FROM v_mom x JOIN v_months m ON m.prev_month = x.month
  JOIN v_portfolio n ON n.lan = x.lan AND n.month = m.month) WHERE p_is_live AND is_live AND month(month) IN (3, 6, 9, 12) AND p_dpd - coalesce(dpd, 0) > 15
  AND next_dpd >= p_dpd
