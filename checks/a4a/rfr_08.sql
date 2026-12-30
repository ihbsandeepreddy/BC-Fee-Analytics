-- RFR-08 Written-off or sold loans live again, or moved out early.
-- requires: portfolio
-- months: 2
-- needs: portfolio.product_category_new
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_product_category_new AS label_last_month, product_category_new AS label_now, dpd,
       p_bucket AS expected, bucket AS actual, closing_pos AS amount_at_risk,
       CASE WHEN is_live THEN 'written off, sold or closed loan is live again' ELSE 'written off or sold at 90 DPD or less' END AS reason, CASE WHEN is_live THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND closing_pos > 0 AND ((is_live AND NOT p_is_live)
  OR (p_is_live AND bucket IN ('Written off', 'Sold') AND coalesce(p_dpd, 0) <= 90 AND coalesce(dpd, 0) <= 90))
