-- ATC-16 Fall in balance against principal paid.
-- requires: portfolio
-- months: 2
-- needs: portfolio.principal_paid
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with,
       principal_moved AS expected, p_closing_pos - closing_pos AS actual, (p_closing_pos - closing_pos) - principal_moved AS difference, abs((p_closing_pos - closing_pos) - principal_moved) AS amount_at_risk,
       CASE WHEN p_closing_pos - closing_pos > principal_moved THEN 'balance fell by more than the principal paid' ELSE 'principal paid is more than the fall in balance' END AS reason, 'Medium' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live AND closing_pos <= p_closing_pos + {{limit_amount}}
  AND abs((p_closing_pos - closing_pos) - principal_moved) > {{limit_amount}}
