-- INT-03 Interest rate and interest paid by loan: IRR against the median of the same product, and
-- interest paid above the most the loan can have earned (disbursed amount x IRR x days / 365).
-- requires: portfolio
-- needs: portfolio.accounting_irr
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param max_points = 3
-- param tolerance_pct = 5
-- param min_amount = 100
WITH m AS (
  SELECT coalesce(product_id, product_name, product_type, '') AS prod, median(accounting_irr) AS mid
  FROM v_portfolio WHERE is_live AND accounting_irr > 0 GROUP BY 1),
x AS (
  SELECT p.*, m.mid, disbursement_amount * accounting_irr / 100 * days(disbursement_date, month) / 365 AS most
  FROM v_portfolio p LEFT JOIN m ON m.prod = coalesce(product_id, product_name, product_type, '') WHERE is_live),
y AS (
  SELECT *, concat_ws('; ',
    CASE WHEN coalesce(accounting_irr, 0) <= 0 THEN 'interest rate (IRR) blank or zero' END,
    CASE WHEN accounting_irr > 0 AND abs(accounting_irr - mid) > {{max_points}} THEN 'IRR more than ' || {{max_points}} || ' points from the product''s median' END,
    CASE WHEN accounting_irr > 0 AND interest_paid > most * (1 + {{tolerance_pct}} / 100.0) + {{min_amount}}
         THEN 'interest paid above the most the loan can have earned' END) AS reason
  FROM x)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, product_id, month AS as_on_date,
       accounting_irr, round(mid, 2) AS product_median_irr, disbursement_date, disbursement_amount,
       round(most, 2) AS expected, interest_paid AS actual, round(interest_paid - most, 2) AS difference,
       CASE WHEN reason LIKE '%interest paid%' THEN round(interest_paid - most, 2) END AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%interest paid%' THEN 'High' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM y WHERE reason <> ''
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
