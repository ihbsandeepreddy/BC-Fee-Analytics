-- NPA-18 Old overdue loans not written off.
-- requires: portfolio
-- needs: portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param max_dpd_live = 360
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, disbursement_date, max_dpd,
       {{max_dpd_live}} AS expected, dpd AS actual, closing_pos AS amount_at_risk, 'live loan is past the write-off point' AS reason,
       CASE WHEN dpd > 2 * {{max_dpd_live}} THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_portfolio WHERE is_live AND closing_pos > 0 AND dpd > {{max_dpd_live}}
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
