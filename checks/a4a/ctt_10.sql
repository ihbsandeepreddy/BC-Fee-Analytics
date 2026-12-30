-- CTT-10 Loan count roll-forward by branch.
-- requires: portfolio
-- months: 2
-- population: SELECT count(DISTINCT branch_code) FROM v_moves
-- param min_loans = 5
WITH b AS (
  SELECT branch_code, month, prev_month, coalesce(sum(loans) FILTER (WHERE moved_from LIKE 'DPD%'), 0) AS opening,
         coalesce(sum(loans) FILTER (WHERE moved_from = 'New loan' AND moved_to LIKE 'DPD%'), 0) AS new_loans,
         coalesce(sum(loans) FILTER (WHERE moved_from LIKE 'DPD%' AND moved_to IN ('Written off', 'Sold', 'Closed')), 0) AS left_book,
         coalesce(sum(loans) FILTER (WHERE moved_to LIKE 'DPD%'), 0) AS closing,
         coalesce(sum(loans) FILTER (WHERE moved_from = 'Not in the file' AND moved_to LIKE 'DPD%'), 0) AS appeared,
         coalesce(sum(loans) FILTER (WHERE moved_from LIKE 'DPD%' AND moved_to = 'Not in the file' AND pos_before > 0), 0) AS missing,
         sum(pos_before) FILTER (WHERE moved_to = 'Not in the file') AS missing_pos
  FROM v_moves GROUP BY ALL)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, prev_month AS compared_with, opening, new_loans, left_book, appeared, missing, opening + new_loans - left_book AS expected, closing AS actual,
       closing - (opening + new_loans - left_book) AS difference, missing_pos AS amount_at_risk,
       appeared || ' old loans appeared and ' || missing || ' left the file' AS reason, 'Medium' AS severity
FROM b WHERE appeared + missing >= {{min_loans}}
