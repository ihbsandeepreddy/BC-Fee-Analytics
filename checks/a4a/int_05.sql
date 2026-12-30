-- INT-05 Interest rate changed.
-- requires: portfolio
-- months: 2
-- needs: portfolio.accounting_irr
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
-- param limit_amount = 100
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with,
       CASE WHEN rate_changed THEN p_accounting_irr ELSE round(allowed, 2) END AS expected, CASE WHEN rate_changed THEN accounting_irr ELSE interest_moved END AS actual, CASE WHEN rate_changed THEN closing_pos ELSE interest_moved - allowed END AS amount_at_risk,
       CASE WHEN rate_changed THEN 'interest rate changed' ELSE 'interest paid in the month is above what the rate allows' END AS reason, CASE WHEN accounting_irr > p_accounting_irr + 0.01 OR NOT rate_changed THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM (
  SELECT *, abs(accounting_irr - p_accounting_irr) > 0.01 AS rate_changed,
         p_closing_pos * p_accounting_irr / 100 * gap_days / 365 + coalesce(p_drs_int, 0) AS allowed
  FROM v_mom WHERE is_here AND was_here AND is_live AND p_is_live) WHERE rate_changed OR interest_moved > allowed * 1.25 + {{limit_amount}}
