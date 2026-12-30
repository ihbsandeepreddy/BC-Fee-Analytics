-- NPA-09 Behind schedule but no days past due: the balance of live loans at DPD 0 against an equal
-- instalment schedule (one instalment of grace).
-- requires: portfolio
-- needs: portfolio.original_tenure, portfolio.accounting_irr, portfolio.emi_frequency
-- population: SELECT count(*) FROM v_portfolio WHERE is_live AND dpd = 0
-- param tolerance_pct = 10
WITH p AS (
  SELECT lan, customer_id, branch_code, product_type, month, dpd, disbursement_date, disbursement_amount, closing_pos, accounting_irr,
         original_tenure, emi_frequency, _load_id, _row_no, CASE upper(left(trim(emi_frequency), 1)) WHEN 'W' THEN 7 WHEN 'F' THEN 14 WHEN 'B' THEN 14 WHEN 'M' THEN 30.4375 WHEN 'Q' THEN 91.3125 END AS period_days
  FROM v_portfolio WHERE is_live AND dpd = 0 AND closing_pos > 0 AND accounting_irr > 0 AND original_tenure > 0),
s AS (
  SELECT *, 1 + accounting_irr / 100.0 * period_days / 365 AS g,
         least(original_tenure, greatest(0, floor(days(disbursement_date, month) / period_days) - 1)) AS instalments_due
  FROM p WHERE period_days IS NOT NULL),
x AS (
  SELECT *, disbursement_amount * (pow(g, original_tenure) - pow(g, instalments_due)) / (pow(g, original_tenure) - 1) AS scheduled FROM s)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, disbursement_date, disbursement_amount,
       accounting_irr, original_tenure, emi_frequency, instalments_due, round(scheduled, 2) AS expected, closing_pos AS actual,
       round(closing_pos - scheduled, 2) AS difference, closing_pos * base_rate_pct(product_type) / 100 / 12 AS amount_at_risk,
       'balance is behind the repayment schedule but DPD is zero' AS reason,
       CASE WHEN closing_pos - scheduled > disbursement_amount * 0.25 THEN 'High' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE closing_pos - scheduled > disbursement_amount * {{tolerance_pct}} / 100.0
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
