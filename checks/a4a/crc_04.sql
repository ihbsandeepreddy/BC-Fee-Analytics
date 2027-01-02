-- CRC-04 Loan details agree with the Disbursement register.
-- requires: disbursements, portfolio
-- population: SELECT count(*) FROM silver_disbursements
WITH e AS (
  SELECT customer_id, min(disbursement_date) AS first_loan FROM v_disb WHERE customer_id IS NOT NULL GROUP BY ALL),
x AS (
  SELECT r.*, p.customer_id AS pf_customer, p.branch_code AS pf_branch, p.product_type AS pf_product, e.first_loan,
         concat_ws('; ',
           CASE WHEN p.customer_id <> r.customer_id THEN 'customer differs' END,
           CASE WHEN p.branch_code <> r.branch_code THEN 'branch differs' END,
           CASE WHEN p.product_type <> r.product_type AND base_rate_pct(p.product_type) IS DISTINCT FROM base_rate_pct(r.product_type) THEN 'product with another fee rate' END,
           CASE WHEN upper(r.is_existing_client) LIKE 'NEW%' AND e.first_loan < r.disbursement_date THEN 'customer marked New has an earlier loan' END) AS reason
  FROM silver_disbursements r LEFT JOIN v_last p ON p.lan = r.lan LEFT JOIN e ON e.customer_id = r.customer_id)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, concat_ws(' / ', customer_id, branch_code, product_type) AS expected, concat_ws(' / ', pf_customer, pf_branch, pf_product) AS actual,
       is_existing_client, first_loan AS first_loan_of_customer, disbursement_amount AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%customer differs%' OR reason LIKE '%fee rate%' THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE reason <> ''
