-- DBR-13 Unusual lending day in a branch.
-- requires: portfolio
-- population: SELECT count(DISTINCT branch_code || CAST(disbursement_date AS VARCHAR)) FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param min_loans = 20
-- param times = 5
WITH d AS (SELECT branch_code, disbursement_date, count(*) AS loans, sum(disbursement_amount) AS amount, count(DISTINCT disbursement_amount) AS sizes
  FROM v_disb WHERE branch_code IS NOT NULL AND disbursement_date BETWEEN {{fy_start}} AND {{fy_end}} GROUP BY ALL),
m AS (SELECT branch_code, median(loans) AS usual, count(*) AS lending_days FROM d GROUP BY ALL)
SELECT d.branch_code || '|' || CAST(disbursement_date AS VARCHAR) AS entity_id, 'branch' AS entity_type, d.branch_code, disbursement_date AS as_on_date, sizes AS different_amounts,
       usual AS expected, loans AS actual, loans - usual AS difference, amount AS amount_at_risk, 'far more loans than on a usual day of the branch' AS reason,
       CASE WHEN loans > 10 * usual THEN 'High' ELSE 'Medium' END AS severity
FROM d JOIN m ON m.branch_code = d.branch_code WHERE loans >= {{min_loans}} AND lending_days >= 5 AND loans > {{times}} * usual
