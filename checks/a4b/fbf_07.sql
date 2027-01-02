-- FBF-07 Product relabelled for a higher rate: PRODUCT_TYPE in the portfolio file against the
-- disbursement register, and loans whose PRODUCT_TYPE changes during their life. Flags any
-- loan moved into BSS or OTHER after disbursement. Where the register and the Portfolio file
-- call more than max_lines loans differently in the same way, it is one line for the pair of
-- products: a difference in labels to clear with the Bank, not one finding for each loan.
-- requires: portfolio
-- partial: disbursements
-- needs: portfolio.product_type
-- population: SELECT count(DISTINCT lan) FROM v_portfolio
-- param max_lines = 1000
WITH reg AS (
  SELECT r.lan, p.branch_code, (SELECT max(month) FROM v_months) AS month, r.product_type AS was, p.product_type AS now, p.closing_pos AS pos, r.product_type AS reg
  FROM silver_disbursements r JOIN v_last p ON p.lan = r.lan WHERE r.product_type <> p.product_type
  QUALIFY row_number() OVER (PARTITION BY r.lan ORDER BY r._row_no) = 1),
ch AS (
  SELECT * FROM reg
  UNION ALL
  SELECT lan, any_value(branch_code ORDER BY month), min(month), any_value(p_product_type ORDER BY month), any_value(product_type ORDER BY month DESC), max(closing_pos), NULL
  FROM v_mom WHERE is_here AND was_here AND product_type <> p_product_type AND lan NOT IN (SELECT lan FROM reg) GROUP BY lan),
pairs AS (
  SELECT reg, now, count(*) AS loans, sum(pos) AS pos FROM ch WHERE reg IS NOT NULL AND reg <> now
  GROUP BY ALL HAVING count(*) > {{max_lines}})
SELECT 'product|' || reg || '|' || now AS entity_id, 'product' AS entity_type, NULL AS lan, NULL AS branch_code, (SELECT max(month) FROM v_months) AS as_on_date, loans,
       reg AS expected, now AS actual, pos * (base_rate_pct(now) - base_rate_pct(reg)) / 100 / 12 AS amount_at_risk,
       'loans marked ' || reg || ' in the Disbursement register are ' || now || ' in the Portfolio file: clear the product with the Bank' AS reason, 'High' AS severity
FROM pairs
UNION ALL
SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, month AS as_on_date, 1, was AS expected,
       now AS actual, pos * (base_rate_pct(now) - base_rate_pct(was)) / 100 / 12 AS amount_at_risk,
       'product changed from ' || was || ' to ' || now AS reason,
       CASE WHEN now IN ('BSS', 'OTHER') AND base_rate_pct(now) > base_rate_pct(was) THEN 'High' ELSE 'Medium' END AS severity
FROM ch ANTI JOIN pairs USING (reg, now)
