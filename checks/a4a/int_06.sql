-- INT-06 Instalment against the interest rate.
-- requires: disbursements, portfolio
-- needs: disbursements.emi_amount, portfolio.accounting_irr, portfolio.maturity_date, portfolio.emi_frequency
-- population: SELECT count(*) FROM silver_disbursements WHERE emi_amount > 0
-- param max_points = 5
WITH p AS (
  SELECT r.*, p.maturity_date, p.emi_frequency, p.accounting_irr, instalment_days(p.emi_frequency) AS period
  FROM silver_disbursements r JOIN v_portfolio p ON p.lan = r.lan
  WHERE r.emi_amount > 0 AND r.disbursement_amount > 0
  QUALIFY row_number() OVER (PARTITION BY r.lan ORDER BY p.month DESC, p._row_no) = 1),
n AS (SELECT *, greatest(1, round(days(disbursement_date, maturity_date) / period)) AS instalments FROM p WHERE period > 0 AND maturity_date > disbursement_date),
i AS (SELECT *, CAST(instalments * emi_amount - disbursement_amount AS DOUBLE) AS interest FROM n),
x AS (SELECT *, round(100.0 * 6 * (365.25 / period) * interest / (3 * disbursement_amount * (instalments + 1) + interest * (instalments - 1)), 2) AS rate FROM i)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, disbursement_amount, emi_amount, emi_frequency, maturity_date, instalments, accounting_irr AS expected, rate AS actual, round(rate - accounting_irr, 2) AS difference,
       round(abs(interest - interest * accounting_irr / nullif(rate, 0)), 2) AS amount_at_risk,
       CASE WHEN interest < 0 THEN 'the instalments do not repay the loan' WHEN rate > accounting_irr THEN 'instalment gives a higher rate than recorded'
            ELSE 'instalment gives a lower rate than recorded' END AS reason,
       CASE WHEN interest < 0 OR rate > accounting_irr THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE interest < 0 OR (accounting_irr > 0 AND abs(rate - accounting_irr) > {{max_points}})
