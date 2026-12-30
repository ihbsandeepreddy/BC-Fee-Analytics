-- ATC-12 Loan amounts agree with each other: disbursed vs sanctioned, balance vs disbursed and
-- principal paid, and the parts of the balance. One exception per loan with every reason;
-- the difference is CLOSING_POS less (disbursed - principal paid).
-- requires: portfolio
-- needs: portfolio.disbursement_amount
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param tolerance = 1
-- param balance_tolerance = 100
WITH x AS (
  SELECT *, disbursement_amount - principal_paid AS computed_pos, concat_ws('; ',
    CASE WHEN disbursement_amount > sanction_amount + {{tolerance}} THEN 'disbursed more than sanctioned' END,
    CASE WHEN closing_pos > disbursement_amount + {{tolerance}} THEN 'principal outstanding above the amount disbursed' END,
    CASE WHEN closing_pos - (disbursement_amount - principal_paid) > {{balance_tolerance}} THEN 'principal outstanding above disbursed less principal paid' END,
    CASE WHEN closing_pos - (disbursement_amount - principal_paid) < -{{balance_tolerance}} THEN 'principal outstanding below disbursed less principal paid' END,
    CASE WHEN closing_pos < 0 THEN 'negative principal outstanding' END,
    CASE WHEN principal_paid < 0 OR interest_paid < 0 THEN 'negative principal or interest paid' END,
    CASE WHEN abs(closing_pos - (future_pos + drs_pos)) > {{tolerance}} THEN 'FuturePOS + DrsPOS does not agree to the balance' END,
    CASE WHEN abs(gross_loans_and_advances - (closing_pos + drs_int)) > {{tolerance}} THEN 'gross loans is not the balance plus overdue interest' END,
    CASE WHEN ead < gross_loans_and_advances - {{tolerance}} THEN 'EAD below gross loans' END) AS reason
  FROM v_portfolio WHERE is_live)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, dpd,
       sanction_amount, disbursement_amount, principal_paid, computed_pos AS expected, closing_pos AS actual,
       closing_pos - computed_pos AS difference, future_pos, drs_pos, drs_int, gross_loans_and_advances, ead,
       greatest(abs(closing_pos - computed_pos), disbursement_amount - sanction_amount, closing_pos - disbursement_amount) AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%above%' AND is_standard THEN 'High' WHEN reason LIKE '%more than sanctioned%' THEN 'High' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE reason <> ''
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
