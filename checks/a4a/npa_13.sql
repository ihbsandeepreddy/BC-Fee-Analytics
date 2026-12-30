-- NPA-13 DPD fell with no payment.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd, portfolio.principal_paid
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param min_share_pct = 50
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_dpd AS dpd_last_month, dpd,
       round(needed, 2) AS expected, paid AS actual, closing_pos AS amount_at_risk,
       CASE WHEN paid <= 0 THEN 'DPD fell with no payment in the month' ELSE 'payment is too small for the fall in DPD' END AS reason, CASE WHEN p_dpd > 90 AND coalesce(dpd, 0) <= 90 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM (
  SELECT *, coalesce(principal_moved, 0) + coalesce(interest_moved, 0) AS paid,
         (coalesce(p_drs_pos, 0) + coalesce(p_drs_int, 0)) * (p_dpd - coalesce(dpd, 0)) / p_dpd AS needed
  FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live AND p_dpd > 0 AND coalesce(dpd, 0) < p_dpd AND closing_pos > 0) WHERE paid <= 0 OR (p_dpd - coalesce(dpd, 0) > 30 AND paid < needed * {{min_share_pct}} / 100)
