-- DTL-09 Instalment count did not move with time. BALANCE_TENURE counts instalments gone by in
-- some files and instalments left in others: v_tenure says which, from the loans' dates.
-- requires: portfolio
-- months: 2
-- needs: portfolio.balance_tenure, portfolio.emi_frequency
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, prev_month AS compared_with, p_balance_tenure AS count_last_month, emi_frequency,
       CASE WHEN by_gone THEN 'instalments gone by' ELSE 'instalments left' END AS balance_tenure_counts,
       CASE WHEN by_gone THEN p_balance_tenure + due ELSE greatest(p_balance_tenure - due, 0) END AS expected, balance_tenure AS actual, closing_pos AS amount_at_risk,
       CASE WHEN by_gone AND balance_tenure < p_balance_tenure THEN 'instalments gone by went down'
            WHEN by_gone THEN 'instalments gone by did not go up enough'
            WHEN balance_tenure > p_balance_tenure THEN 'instalments left went up' ELSE 'instalments left did not come down enough' END AS reason,
       CASE WHEN by_gone AND balance_tenure < p_balance_tenure OR NOT by_gone AND balance_tenure > p_balance_tenure THEN 'High' ELSE 'Low' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM (SELECT *, round(gap_days / instalment_days(emi_frequency)) AS due, (SELECT by_gone FROM v_tenure) AS by_gone FROM v_mom)
WHERE is_here AND was_here AND is_live AND p_is_live AND coalesce(dpd, 0) = 0 AND coalesce(p_dpd, 0) = 0 AND (by_gone OR p_balance_tenure > 0) AND closing_pos > 0
  AND tenure_behind(balance_tenure, p_balance_tenure, gap_days, emi_frequency, by_gone)
