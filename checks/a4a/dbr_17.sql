-- DBR-17 Loans soon after the centre was formed.
-- requires: disbursements
-- needs: disbursements.center_creation_date, disbursements.disbursement_date
-- population: SELECT count(*) FROM silver_disbursements WHERE center_creation_date >= DATE '1990-01-01'
-- param min_days = 7
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, village, center_creation_date, {{min_days}} AS expected, days(center_creation_date, disbursement_date) AS actual, disbursement_amount AS amount_at_risk,
       CASE WHEN center_creation_date = disbursement_date THEN 'paid on the day the centre was created' ELSE 'paid within days of the centre being created' END AS reason,
       CASE WHEN center_creation_date = disbursement_date THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM silver_disbursements WHERE days(center_creation_date, disbursement_date) >= 0 AND days(center_creation_date, disbursement_date) < {{min_days}}
