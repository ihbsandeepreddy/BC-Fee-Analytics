-- DTL-01 Dates in the wrong order: receipt before disbursement, account closed before
-- opened, policy cancelled before issued, write-off before disbursement, customer created
-- after the loan, and portfolio dates after the file's REPORT_MONTH.
-- requires: portfolio
-- population: SELECT count(*) FROM silver_collections
WITH x AS (
  SELECT 'collections' AS report, c.receipt_id AS k, c.lan, NULL AS customer_id,
         'receipt dated before disbursement' AS reason, c.receipt_date AS d1,
         d.disbursement_date AS d2, c._row_no AS rn
  FROM silver_collections c JOIN v_disb d ON d.lan = c.lan
  WHERE c.receipt_date < d.disbursement_date
  UNION ALL
  SELECT 'accounts_opened', account_number_masked, NULL, customer_id,
         'account closed before it was opened', account_closure_date, account_opening_date, _row_no
  FROM silver_accounts_opened WHERE account_closure_date < account_opening_date
  UNION ALL
  SELECT 'insurance', policy_number, lan, customer_id, 'policy cancelled before issue',
         policy_cancellation_date, insurance_date, _row_no
  FROM silver_insurance WHERE policy_cancellation_date < insurance_date
  UNION ALL
  SELECT 'loan_events', e.lan || '|' || e.event_type, e.lan, NULL, 'event before disbursement',
         e.event_date, d.disbursement_date, e._row_no
  FROM silver_loan_events e JOIN v_disb d ON d.lan = e.lan WHERE e.event_date < d.disbursement_date
  UNION ALL
  SELECT 'customer_master', c.customer_id, min(d.lan), c.customer_id,
         'customer created after the loan was disbursed', min(c.customer_creation_date),
         min(d.disbursement_date), min(c._row_no)
  FROM v_customer c JOIN v_disb d ON d.customer_id = c.customer_id
  GROUP BY c.customer_id HAVING min(c.customer_creation_date) > min(d.disbursement_date)
  UNION ALL
  SELECT 'portfolio', lan || '|' || CAST(month AS VARCHAR), lan, customer_id,
         'disbursement date after the REPORT_MONTH', disbursement_date, month, _row_no
  FROM v_portfolio WHERE disbursement_date > month)
SELECT k AS entity_id, 'record' AS entity_type, lan, customer_id, reason,
       CAST(d1 AS VARCHAR) AS actual, CAST(d2 AS VARCHAR) AS expected,
       report AS source_report, rn AS source_row_no, 'High' AS severity
FROM x
