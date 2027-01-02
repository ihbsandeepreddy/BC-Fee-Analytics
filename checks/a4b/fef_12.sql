-- FEF-12 Same staff ID submits and pays out the loan.
-- requires: disbursements
-- needs: disbursements.submitted_by, disbursements.disbursed_by
-- population: SELECT count(*) FROM silver_disbursements WHERE submitted_by IS NOT NULL
-- param most_pct = 20
WITH r AS (
  SELECT *, submitted_by = disbursed_by AS same_person, coalesce(upper(trim(employee_approval)) IN ('NA', 'N/A', 'N.A.', '', 'NO', '0'), TRUE) AS no_approval
  FROM silver_disbursements WHERE submitted_by IS NOT NULL),
m AS (
  SELECT last_day(disbursement_date) AS month, count(*) AS loans, count(*) FILTER (WHERE same_person) AS n_same, count(*) FILTER (WHERE no_approval) AS n_no_approval,
         sum(disbursement_amount) FILTER (WHERE same_person) AS amount, 100.0 * count(*) FILTER (WHERE same_person) / count(*) AS pct
  FROM r GROUP BY ALL)
SELECT 'same_person|' || CAST(month AS VARCHAR) AS entity_id, 'month' AS entity_type, NULL AS lan, NULL AS customer_id, NULL AS branch_code, NULL AS product_type, month AS as_on_date, NULL::DATE AS disbursement_date,
       NULL AS submitted_by, loans, n_no_approval AS loans_without_approval, 0 AS expected, n_same AS actual, amount AS amount_at_risk,
       'the same staff ID submitted and paid out ' || round(pct, 1) || '% of the month''s loans' AS reason, 'High' AS severity, NULL AS source_load_id, NULL AS source_row_no
FROM m WHERE pct > {{most_pct}}
UNION ALL
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, submitted_by, NULL, NULL, NULL, NULL, disbursement_amount, 'the same staff ID submitted and paid out the loan' || CASE WHEN no_approval THEN ', with no approval recorded' ELSE '' END, 'Medium', _load_id AS source_load_id, _row_no AS source_row_no
FROM r WHERE same_person AND last_day(disbursement_date) IN (SELECT month FROM m WHERE pct <= {{most_pct}})
