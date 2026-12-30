-- FBF-07 Product relabelled for a higher rate: PRODUCT_TYPE in the portfolio file against the
-- disbursement register, and loans whose PRODUCT_TYPE changes during their life. Flags any
-- loan moved into BSS or OTHER after disbursement.
-- requires: portfolio
-- partial: disbursements
-- needs: portfolio.product_type
-- population: SELECT count(DISTINCT lan) FROM v_portfolio
WITH p AS (
  SELECT lan, month, product_type, closing_pos, branch_code,
         lag(product_type) OVER (PARTITION BY lan ORDER BY month) AS prev_type FROM v_portfolio),
ch AS (
  SELECT p.lan, p.branch_code, min(p.month) AS month, coalesce(r.product_type, any_value(p.prev_type)) AS was,
         any_value(p.product_type ORDER BY p.month DESC) AS now, max(p.closing_pos) AS pos
  FROM p LEFT JOIN silver_disbursements r USING (lan)
  WHERE (p.prev_type IS NOT NULL AND p.product_type <> p.prev_type)
     OR (r.product_type IS NOT NULL AND p.product_type <> r.product_type)
  GROUP BY p.lan, p.branch_code, r.product_type)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, month AS as_on_date, was AS expected,
       now AS actual, pos * (base_rate_pct(now) - base_rate_pct(was)) / 100 / 12 AS amount_at_risk,
       'product changed from ' || was || ' to ' || now AS reason,
       CASE WHEN now IN ('BSS', 'OTHER') AND base_rate_pct(now) > base_rate_pct(was) THEN 'High' ELSE 'Medium' END AS severity
FROM ch
