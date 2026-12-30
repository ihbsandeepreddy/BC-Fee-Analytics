-- ATC-17 Amounts paid to date went down.
-- requires: portfolio
-- months: 2
-- needs: portfolio.principal_paid
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, principal_moved, interest_moved,
       p_principal_paid + coalesce(p_interest_paid, 0) AS expected, principal_paid + coalesce(interest_paid, 0) AS actual, greatest(-1 * coalesce(principal_moved, 0), 0) + greatest(-1 * coalesce(interest_moved, 0), 0) AS amount_at_risk,
       CASE WHEN principal_moved < -1 * {{limit_amount}} THEN 'principal paid to date went down' ELSE 'interest paid to date went down' END AS reason, 'High' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM v_mom WHERE is_here AND was_here AND (principal_moved < -1 * {{limit_amount}} OR interest_moved < -1 * {{limit_amount}})
