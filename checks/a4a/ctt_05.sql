-- CTT-05 Movement in Standard AUM.
-- requires: portfolio
-- months: 2
-- population: SELECT count(DISTINCT branch_code) FROM v_moves
-- param limit_pct = 25
-- param limit_amount = 1000000
WITH b AS (
  SELECT branch_code, month, prev_month,
         sum(pos_before) FILTER (WHERE moved_from IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90')) AS opening,
         sum(pos_after) FILTER (WHERE moved_to IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90')) AS closing,
         sum(pos_after) FILTER (WHERE moved_from = 'New loan' AND moved_to IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90')) AS new_loans,
         sum(pos_before) FILTER (WHERE moved_from IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90') AND moved_to = 'DPD above 90') AS moved_to_npa,
         sum(pos_after) FILTER (WHERE moved_from = 'DPD above 90' AND moved_to IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90')) AS back_from_npa,
         sum(pos_before) FILTER (WHERE moved_from IN ('DPD 0', 'DPD 1-30', 'DPD 31-60', 'DPD 61-90') AND moved_to IN ('Written off', 'Sold')) AS written_off_or_sold
  FROM v_moves GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, prev_month AS compared_with, new_loans, moved_to_npa, back_from_npa, written_off_or_sold,
       coalesce(opening, 0) AS expected, coalesce(closing, 0) AS actual, coalesce(closing, 0) - coalesce(opening, 0) AS difference,
       abs(coalesce(closing, 0) - coalesce(opening, 0)) AS amount_at_risk,
       CASE WHEN coalesce(closing, 0) > coalesce(opening, 0) THEN 'Standard AUM rose sharply' ELSE 'Standard AUM fell sharply' END AS reason, 'Medium' AS severity
FROM b WHERE abs(coalesce(closing, 0) - coalesce(opening, 0)) > greatest({{limit_amount}}, coalesce(opening, 0) * {{limit_pct}} / 100)
