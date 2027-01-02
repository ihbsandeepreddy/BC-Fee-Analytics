-- RFR-11 Disbursements of the month in both files, by branch.
-- requires: disbursements, portfolio
-- needs: disbursements.disbursement_amount, disbursements.disbursement_date
-- population: SELECT count(DISTINCT (branch_code, last_day(disbursement_date))) FROM silver_disbursements
WITH r AS (
  SELECT branch_code, last_day(disbursement_date) AS month, count(DISTINCT lan) AS loans, sum(disbursement_amount) AS amount,
         count(DISTINCT lan) FILTER (WHERE lan NOT IN (SELECT lan FROM v_last)) AS missing,
         sum(disbursement_amount) FILTER (WHERE lan NOT IN (SELECT lan FROM v_last)) AS missing_amount
  FROM silver_disbursements WHERE disbursement_date IS NOT NULL GROUP BY ALL),
p AS (
  SELECT branch_code, last_day(disbursement_date) AS month, count(*) AS loans, sum(disbursement_amount) AS amount
  FROM v_last WHERE last_day(disbursement_date) IN (SELECT month FROM r) GROUP BY ALL),
x AS (
  SELECT coalesce(r.branch_code, p.branch_code) AS branch_code, coalesce(r.month, p.month) AS month, coalesce(r.loans, 0) AS loans, coalesce(p.loans, 0) AS pf_loans,
         coalesce(r.amount, 0) AS amount, coalesce(p.amount, 0) AS pf_amount, coalesce(missing, 0) AS missing, coalesce(missing_amount, 0) AS missing_amount
  FROM r FULL OUTER JOIN p ON p.branch_code = r.branch_code AND p.month = r.month)
SELECT coalesce(branch_code, '(blank)') || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date,
       loans AS loans_in_register, pf_loans AS loans_in_portfolio, missing AS not_in_portfolio, missing_amount AS amount_not_in_portfolio,
       amount AS expected, pf_amount AS actual, pf_amount - amount AS difference, greatest(abs(pf_amount - amount), missing_amount) AS amount_at_risk,
       CASE WHEN missing > 0 THEN missing || ' loans of the register are not in the Portfolio file'
            WHEN pf_loans > loans THEN 'loans in the Portfolio file that the register does not have' ELSE 'loans or amounts under another branch' END AS reason,
       CASE WHEN missing > 0.05 * loans THEN 'High' ELSE 'Medium' END AS severity
FROM x WHERE month BETWEEN (SELECT min(month) FROM v_months) AND (SELECT max(month) FROM v_months) AND (loans <> pf_loans OR amount <> pf_amount)
