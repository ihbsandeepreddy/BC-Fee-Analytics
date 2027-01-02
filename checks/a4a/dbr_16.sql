-- DBR-16 One staff ID behind too many loans.
-- requires: disbursements
-- needs: disbursements.submitted_by
-- population: SELECT count(DISTINCT submitted_by) FROM silver_disbursements
-- param max_loans = 30
-- param min_branches = 3
WITH d AS (
  SELECT submitted_by, coalesce(submission_date, disbursement_date) AS day, count(*) AS n
  FROM silver_disbursements WHERE submitted_by IS NOT NULL GROUP BY ALL),
p AS (SELECT submitted_by, max(n) AS peak, min(day) FILTER (WHERE n = top) AS peak_day, count(*) FILTER (WHERE n > {{max_loans}}) AS busy_days, median(n) AS usual FROM (SELECT *, max(n) OVER (PARTITION BY submitted_by) AS top FROM d) GROUP BY ALL),
s AS (
  SELECT submitted_by, count(*) AS loans, count(DISTINCT branch_code) AS branches, sum(disbursement_amount) AS amount,
         mode(branch_code ORDER BY branch_code) AS branch_code, max(last_day(disbursement_date)) AS month
  FROM silver_disbursements WHERE submitted_by IS NOT NULL GROUP BY ALL)
SELECT submitted_by AS entity_id, 'employee' AS entity_type, branch_code, month AS as_on_date, loans, branches, busy_days, peak_day, usual AS usual_loans_a_day,
       {{max_loans}} AS expected, peak AS actual, amount AS amount_at_risk,
       concat_ws('; ', CASE WHEN peak > {{max_loans}} THEN peak || ' loans submitted on one day' END, CASE WHEN branches >= {{min_branches}} THEN 'loans in ' || branches || ' branches' END) AS reason,
       CASE WHEN peak > {{max_loans}} OR branches > 5 THEN 'High' ELSE 'Medium' END AS severity
FROM s JOIN p USING (submitted_by) WHERE peak > {{max_loans}} OR branches >= {{min_branches}}
