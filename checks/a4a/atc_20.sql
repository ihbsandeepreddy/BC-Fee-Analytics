-- ATC-20 Insurance premium taken with the loan.
-- requires: disbursements
-- needs: disbursements.cli_premium, disbursements.disbursement_amount
-- population: SELECT count(*) FROM silver_disbursements WHERE cli_premium IS NOT NULL
-- param max_pct = 4.5
-- param most_pay_pct = 90
WITH x AS (
  SELECT *, coalesce(product_type, '') AS prod, 100.0 * (coalesce(cli_premium, 0) + coalesce(hospicash_premium, 0)) / disbursement_amount AS pct
  FROM silver_disbursements WHERE disbursement_amount > 0),
u AS (SELECT prod, 100.0 * count(*) FILTER (WHERE cli_premium > 0) / count(*) AS pay, median(pct) FILTER (WHERE cli_premium > 0) AS usual FROM x GROUP BY ALL),
y AS (
  SELECT x.*, u.usual, CASE WHEN cli_premium < 0 OR hospicash_premium < 0 THEN 'premium is negative'
    WHEN coalesce(cli_premium, 0) = 0 AND u.pay >= {{most_pay_pct}} THEN 'no credit life premium, though ' || round(u.pay, 1) || '% of the product''s loans pay it'
    WHEN pct > {{max_pct}} THEN 'premium is ' || round(pct, 2) || '% of the loan' END AS reason
  FROM x JOIN u USING (prod))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, disbursement_amount, hospicash_premium, round(usual * disbursement_amount / 100, 2) AS expected, cli_premium AS actual,
       round(coalesce(cli_premium, 0) - usual * disbursement_amount / 100, 2) AS difference, abs(round(coalesce(cli_premium, 0) - usual * disbursement_amount / 100, 2)) AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%negative%' THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM y WHERE reason IS NOT NULL
