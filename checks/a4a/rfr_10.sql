-- RFR-10 Recoveries on written-off and sold loans.
-- requires: portfolio
-- months: 2
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, product_category_new AS pool,
       p_closing_pos - closing_pos AS expected, principal_moved AS actual, p_closing_pos - closing_pos AS amount_at_risk,
       CASE WHEN coalesce(principal_moved, 0) < p_closing_pos - closing_pos - {{limit_amount}} THEN 'balance of a written-off loan fell without the same amount paid'
            ELSE 'recovery on a written-off loan: trace to the receipt' END AS reason, CASE WHEN coalesce(principal_moved, 0) < p_closing_pos - closing_pos - {{limit_amount}} THEN 'High' ELSE 'Low' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND NOT is_live AND NOT p_is_live AND p_closing_pos - closing_pos > {{limit_amount}}
