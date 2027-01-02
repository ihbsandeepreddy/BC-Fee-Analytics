-- CTT-15 Staff whose lending jumped in a month.
-- requires: disbursements
-- needs: disbursements.submitted_by, disbursements.disbursement_date
-- population: SELECT count(DISTINCT submitted_by) FROM silver_disbursements
-- param min_loans = 60
-- param times = 3
WITH s AS (
  SELECT submitted_by, last_day(disbursement_date) AS month, count(*) AS loans, sum(disbursement_amount) AS amount, mode(branch_code ORDER BY branch_code) AS branch_code
  FROM silver_disbursements WHERE submitted_by IS NOT NULL AND disbursement_date IS NOT NULL GROUP BY ALL),
m AS (SELECT month, median(loans) AS usual FROM s GROUP BY ALL),
x AS (
  SELECT c.*, coalesce(p.loans, m.usual) AS before, p.loans IS NULL AS is_new
  FROM s c JOIN m ON m.month = c.month LEFT JOIN s p ON p.submitted_by = c.submitted_by AND last_day(p.month + INTERVAL 1 DAY) = c.month
  WHERE c.month > (SELECT min(month) FROM s))
SELECT submitted_by || '|' || CAST(month AS VARCHAR) AS entity_id, 'employee' AS entity_type, branch_code, month AS as_on_date, before AS expected, loans AS actual,
       loans - before AS difference, amount AS amount_at_risk,
       CASE WHEN is_new THEN 'staff ID new this month, with far more loans than the others' ELSE 'far more loans than the month before' END AS reason, 'Medium' AS severity
FROM x WHERE loans >= {{min_loans}} AND loans > {{times}} * before
