-- DCI-07 Unusual loan and customer numbers on the live book: the pattern of letters and digits is
-- used by max_share_pct of the loans or fewer.
-- requires: portfolio
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param max_share_pct = 0.01
WITH p AS (
  SELECT lan, customer_id, branch_code, product_type, month, closing_pos, disbursement_date, _load_id, _row_no,
         translate(upper(lan), '012345678BCDEFGHIJKLMNOPQRSTUVWXYZ', '999999999AAAAAAAAAAAAAAAAAAAAAAAAA') AS lan_pattern,
         translate(upper(customer_id), '012345678BCDEFGHIJKLMNOPQRSTUVWXYZ', '999999999AAAAAAAAAAAAAAAAAAAAAAAAA') AS customer_pattern
  FROM v_portfolio WHERE is_live),
l AS (SELECT lan_pattern, count(*) AS n FROM p GROUP BY ALL),
c AS (SELECT customer_pattern, count(*) AS n FROM p WHERE customer_id IS NOT NULL GROUP BY ALL),
t AS (SELECT arg_max(lan_pattern, n) AS usual FROM l),
s AS (SELECT count(*) AS total FROM p)
SELECT p.lan AS entity_id, 'lan' AS entity_type, p.lan, p.customer_id, branch_code, product_type, month AS as_on_date, disbursement_date,
       (SELECT usual FROM t) AS expected, p.lan_pattern AS actual, p.customer_pattern, closing_pos AS amount_at_risk,
       CASE WHEN 100.0 * l.n / total <= {{max_share_pct}} THEN 'loan number does not look like the others'
            ELSE 'customer number does not look like the others' END AS reason, 'Medium' AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM p JOIN l USING (lan_pattern) LEFT JOIN c USING (customer_pattern) CROSS JOIN s
WHERE 100.0 * l.n / total <= {{max_share_pct}} OR 100.0 * c.n / total <= {{max_share_pct}}
QUALIFY row_number() OVER (PARTITION BY p.lan ORDER BY month DESC, _row_no) = 1
