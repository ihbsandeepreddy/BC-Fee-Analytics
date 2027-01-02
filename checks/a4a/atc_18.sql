-- ATC-18 Applied, approved and disbursed amounts.
-- requires: disbursements
-- needs: disbursements.disbursement_amount
-- population: SELECT count(*) FROM silver_disbursements
WITH h AS (
  SELECT count(*) FILTER (WHERE amount_applied > 0) > 0 AS applied, count(*) FILTER (WHERE approved_amount > 0) > 0 AS approved,
         count(*) FILTER (WHERE emi_amount > 0) > 0 AS emi FROM silver_disbursements),
y AS (
  SELECT d.*, concat_ws('; ',
    CASE WHEN coalesce(disbursement_amount, 0) <= 0 THEN 'disbursed amount is blank or zero' END,
    CASE WHEN h.approved AND coalesce(approved_amount, 0) <= 0 THEN 'no approved amount' END,
    CASE WHEN approved_amount > 0 AND disbursement_amount > approved_amount THEN 'disbursed above the approved amount' END,
    CASE WHEN approved_amount > 0 AND disbursement_amount < approved_amount THEN 'disbursed below the approved amount' END,
    CASE WHEN h.applied AND amount_applied > 0 AND approved_amount > amount_applied THEN 'approved above the amount applied for' END,
    CASE WHEN h.emi AND coalesce(emi_amount, 0) <= 0 THEN 'instalment is blank, zero or negative' END,
    CASE WHEN emi_amount >= disbursement_amount AND disbursement_amount > 0 THEN 'instalment as large as the loan' END) AS reason
  FROM silver_disbursements d, h)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, amount_applied, approved_amount AS expected, disbursement_amount AS actual, disbursement_amount - approved_amount AS difference, emi_amount,
       disbursement_amount AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%above the approved%' OR reason LIKE '%disbursed amount is%' THEN 'High' WHEN reason = 'disbursed below the approved amount' THEN 'Low' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM y WHERE reason <> ''
