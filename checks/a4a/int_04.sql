-- INT-04 Interest paid too low for a regular loan: live loans at DPD 0, older than min_days,
-- with interest paid below min_share_pct of the interest earned so far.
-- requires: portfolio
-- needs: portfolio.interest_paid, portfolio.accounting_irr
-- population: SELECT count(*) FROM v_portfolio WHERE is_live AND dpd = 0
-- param min_days = 90
-- param min_share_pct = 50
-- param min_amount = 100
WITH x AS (
  SELECT lan, customer_id, branch_code, product_type, month, dpd, disbursement_date, disbursement_amount, closing_pos, accounting_irr, interest_paid,
         _load_id, _row_no,
         (disbursement_amount + closing_pos) / 2 * accounting_irr / 100 * days(disbursement_date, month) / 365 AS earned
  FROM v_portfolio WHERE is_live AND dpd = 0 AND closing_pos > 0 AND days(disbursement_date, month) > {{min_days}})
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, disbursement_date, disbursement_amount,
       closing_pos, accounting_irr, round(earned, 2) AS expected, interest_paid AS actual, round(interest_paid - earned, 2) AS difference,
       round(earned - interest_paid, 2) AS amount_at_risk, 'regular loan that has paid little interest' AS reason,
       CASE WHEN interest_paid <= 0 THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE interest_paid < earned * {{min_share_pct}} / 100 AND earned - interest_paid > {{min_amount}}
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
