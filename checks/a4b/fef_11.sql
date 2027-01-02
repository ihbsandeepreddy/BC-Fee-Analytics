-- FEF-11 Loans with no staff ID, above all cash loans.
-- requires: disbursements
-- needs: disbursements.submitted_by
-- population: SELECT count(*) FROM silver_disbursements
WITH h AS (SELECT count(submission_date) > 0 AS dated FROM silver_disbursements)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, disbursement_mode, submitted_by, submission_date, utr_number, disbursement_amount AS amount_at_risk,
       concat_ws(', ', CASE WHEN submitted_by IS NULL THEN 'no staff ID' END, CASE WHEN h.dated AND submission_date IS NULL THEN 'no submission date' END,
         CASE WHEN disbursement_mode = 'CASH' THEN 'paid in cash' END) AS reason,
       CASE WHEN disbursement_mode = 'CASH' THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM silver_disbursements, h WHERE submitted_by IS NULL OR (h.dated AND submission_date IS NULL)
