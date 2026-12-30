-- NPA-15 NPA date or category changed.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_dpd AS dpd_last_month, dpd,
       coalesce(CAST(p_npa_tagging_date AS VARCHAR), p_asset_class) AS expected, coalesce(CAST(npa_tagging_date AS VARCHAR), asset_class, 'blank') AS actual, closing_pos AS amount_at_risk,
       CASE WHEN p_npa_tagging_date IS NOT NULL AND npa_tagging_date IS NULL THEN 'NPA date removed while overdue'
            WHEN npa_tagging_date <> p_npa_tagging_date THEN 'NPA date changed' ELSE 'class improved while overdue' END AS reason, 'High' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live AND dpd > 0 AND ((p_npa_tagging_date IS NOT NULL AND npa_tagging_date IS DISTINCT FROM p_npa_tagging_date)
  OR (asset_class = 'STANDARD' AND p_asset_class <> 'STANDARD'))
