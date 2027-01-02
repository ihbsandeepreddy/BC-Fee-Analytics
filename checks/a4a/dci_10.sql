-- DCI-10 One product under more than one fee product.
-- requires: portfolio
-- needs: portfolio.product_id, portfolio.product_type
-- population: SELECT count(DISTINCT product_id) FROM v_portfolio
SELECT 'product_id|' || product_id AS entity_id, 'product' AS entity_type, min(product_name) AS product_name, max(month) AS as_on_date, 1 AS expected, count(DISTINCT product_type) AS actual,
       string_agg(DISTINCT product_type || ' (' || coalesce(business_vertical, 'blank') || ')', ', ' ORDER BY product_type || ' (' || coalesce(business_vertical, 'blank') || ')') AS fee_products, count(*) AS loans, sum(closing_pos) AS amount_at_risk,
       'product is paid at more than one fee rate' AS reason, 'High' AS severity
FROM v_portfolio WHERE is_live AND product_id IS NOT NULL AND product_type IS NOT NULL GROUP BY product_id HAVING count(DISTINCT product_type) > 1
