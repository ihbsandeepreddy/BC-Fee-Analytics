-- CTT-13 Written-off and sold pools.
-- requires: portfolio
-- months: 2
-- needs: portfolio.product_category_new
-- population: SELECT count(DISTINCT product_category_new) FROM v_portfolio WHERE NOT is_live
-- param limit_amount = 100
WITH b AS (
  SELECT month, product_category_new AS pool, count(*) AS loans, sum(closing_pos) AS pos,
         last_day(try_strptime('01' || regexp_extract(product_category_new, '([A-Za-z]{3})[-_ ]?(\d{2})$', 1)
                  || regexp_extract(product_category_new, '([A-Za-z]{3})[-_ ]?(\d{2})$', 2), '%d%b%y')::DATE) AS pool_month
  FROM v_portfolio WHERE NOT is_live AND product_category_new IS NOT NULL GROUP BY ALL)
SELECT CAST(b.month AS VARCHAR) || '|' || b.pool AS entity_id, 'segment' AS entity_type, b.month AS as_on_date, m.prev_month AS compared_with, b.pool,
       p.pos AS pos_last_month, b.pos AS pos_now, coalesce(p.loans, 0) AS expected, b.loans AS actual, b.loans - coalesce(p.loans, 0) AS difference,
       abs(b.pos - coalesce(p.pos, 0)) AS amount_at_risk,
       CASE WHEN b.loans > coalesce(p.loans, 0) THEN 'loans were added to an old pool' ELSE 'balance of the pool rose' END AS reason, 'Medium' AS severity
FROM b JOIN v_months m ON m.month = b.month LEFT JOIN b p ON p.month = m.prev_month AND p.pool = b.pool
WHERE m.prev_month IS NOT NULL
  AND ((b.pool_month <= m.prev_month AND b.loans > coalesce(p.loans, 0)) OR (b.loans <= p.loans AND b.pos > p.pos + {{limit_amount}}))
