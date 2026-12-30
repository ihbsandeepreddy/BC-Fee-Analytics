-- DCI-07 Unusual loan and customer numbers on the live book: the pattern of letters and digits is
-- used by max_share_pct of the loans or fewer.
-- requires: portfolio
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param max_share_pct = 0.01
WITH p AS NOT MATERIALIZED (
  SELECT lan, customer_id, branch_code, product_type, month, closing_pos, disbursement_date, _load_id, _row_no,
         translate(upper(lan), '012345678BCDEFGHIJKLMNOPQRSTUVWXYZ', '999999999AAAAAAAAAAAAAAAAAAAAAAAAA') AS lan_pattern,
         translate(upper(customer_id), '012345678BCDEFGHIJKLMNOPQRSTUVWXYZ', '999999999AAAAAAAAAAAAAAAAAAAAAAAAA') AS customer_pattern
  FROM v_portfolio WHERE is_live),
l AS (SELECT lan_pattern, count(*) AS n FROM p GROUP BY ALL),
c AS (SELECT customer_pattern, count(*) AS n FROM p WHERE customer_id IS NOT NULL GROUP BY ALL),
t AS (SELECT arg_max(lan_pattern, n) AS usual, sum(n) AS total FROM l),
odd_l AS (SELECT lan_pattern FROM l, t WHERE 100.0 * n / total <= {{max_share_pct}}),
odd_c AS (SELECT customer_pattern FROM c, t WHERE 100.0 * n / total <= {{max_share_pct}}),
f AS (SELECT *, lan_pattern IN (FROM odd_l) AS odd_lan FROM p
      WHERE lan_pattern IN (FROM odd_l) OR customer_pattern IN (FROM odd_c))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, disbursement_date,
       (SELECT usual FROM t) AS expected, lan_pattern AS actual, customer_pattern, closing_pos AS amount_at_risk,
       CASE WHEN odd_lan THEN 'loan number does not look like the others'
            ELSE 'customer number does not look like the others' END AS reason, 'Medium' AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM f
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
