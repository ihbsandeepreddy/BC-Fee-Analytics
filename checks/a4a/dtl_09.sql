-- DTL-09 Instalments left did not come down.
-- requires: portfolio
-- months: 2
-- needs: portfolio.balance_tenure, portfolio.emi_frequency
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_balance_tenure AS left_last_month, emi_frequency,
       greatest(p_balance_tenure - round(gap_days / period_days), 0) AS expected, balance_tenure AS actual, closing_pos AS amount_at_risk,
       CASE WHEN balance_tenure > p_balance_tenure THEN 'instalments left went up' ELSE 'instalments left did not come down enough' END AS reason, CASE WHEN balance_tenure > p_balance_tenure THEN 'High' ELSE 'Low' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM (SELECT *, CASE upper(left(trim(emi_frequency), 1)) WHEN 'W' THEN 7 WHEN 'F' THEN 14 WHEN 'B' THEN 14 WHEN 'M' THEN 30.4375 WHEN 'Q' THEN 91.3125 END AS period_days FROM v_mom) WHERE is_here AND was_here AND is_live AND p_is_live AND coalesce(dpd, 0) = 0 AND coalesce(p_dpd, 0) = 0 AND p_balance_tenure > 0 AND closing_pos > 0
  AND balance_tenure > greatest(p_balance_tenure - round(gap_days / period_days) + CASE WHEN period_days <= 14 THEN 1 ELSE 0 END, 0)
