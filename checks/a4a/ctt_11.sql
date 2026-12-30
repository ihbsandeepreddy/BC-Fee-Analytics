-- CTT-11 Why the BC fee moved.
-- requires: portfolio
-- months: 2
-- needs: portfolio.product_type, portfolio.dpd
-- population: SELECT count(*) FROM v_std_aum
-- param limit_pct = 25
SELECT product_type || '|' || CAST(month AS VARCHAR) AS entity_id, 'product' AS entity_type, product_type, month AS as_on_date, prev_month AS compared_with,
       round(due_to_aum, 2) AS due_to_aum, round(due_to_mix, 2) AS due_to_mix, round(due_to_slab, 2) AS due_to_slab,
       round(due_to_days, 2) AS due_to_days, round(fee_before, 2) AS expected, round(fee, 2) AS actual, round(fee - fee_before, 2) AS difference,
       round(abs(fee - fee_before), 2) AS amount_at_risk, 'BC fee moved sharply from last month' AS reason, 'Medium' AS severity
FROM v_fee_moves WHERE abs(fee - fee_before) > fee_before * {{limit_pct}} / 100
