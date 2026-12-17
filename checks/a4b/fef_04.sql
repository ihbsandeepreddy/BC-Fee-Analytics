-- FEF-04 Cash disbursement skimming: share of loans paid out in cash by branch, and complaints
-- of 'received less than sanctioned' or 'cut from loan' matched to cash disbursements.
-- requires: disbursements
-- population: SELECT count(*) FROM silver_disbursements
-- param cash_pct = 5
-- param min_loans = 20
WITH b AS (
  SELECT branch_code, count(*) AS n, count(*) FILTER (WHERE disbursement_mode = 'CASH') AS cash,
         sum(disbursement_amount) FILTER (WHERE disbursement_mode = 'CASH') AS cash_amt
  FROM silver_disbursements GROUP BY ALL),
c AS (
  SELECT c.register_source || '|' || c.complaint_id AS entity_id, c.lan, c.employee_id, d.branch_code, c.complaint_date,
         d.disbursement_amount
  FROM silver_complaints c JOIN silver_disbursements d USING (lan)
  WHERE d.disbursement_mode = 'CASH'
    AND regexp_matches(lower(c.complaint_description), 'less than|cut from|deducted|short|received only'))
SELECT branch_code AS entity_id, 'branch' AS entity_type, NULL AS lan, NULL AS employee_id, branch_code,
       NULL::DATE AS as_on_date, {{cash_pct}} AS expected, round(100.0 * cash / n, 1) AS actual, cash_amt AS amount_at_risk,
       round(100.0 * cash / n, 1) || '% of loans paid out in cash' AS reason, 'Medium' AS severity
FROM b WHERE n >= {{min_loans}} AND 100.0 * cash / n > {{cash_pct}}
UNION ALL
SELECT entity_id, 'complaint', lan, employee_id, branch_code, complaint_date, NULL, NULL, disbursement_amount,
       'complaint of a short payout on a cash disbursement', 'High'
FROM c
