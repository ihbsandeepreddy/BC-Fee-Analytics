-- INT-02 Interest yield on the book: interest collected x 12 / average CLOSING_POS by
-- product and branch over the period, compared with the product's average across branches.
-- requires: portfolio, collections
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio
-- param sd_limit = 2
WITH pos AS (
  SELECT branch_code, coalesce(product_type, 'NOT MAPPED') AS product_type, month, sum(closing_pos) AS pos
  FROM v_portfolio WHERE month BETWEEN {{fy_start}} AND last_day({{fy_end}}) GROUP BY ALL),
prod AS (SELECT lan, any_value(product_type) AS product_type FROM v_portfolio GROUP BY lan),
intr AS (
  SELECT c.branch_code, coalesce(p.product_type, 'NOT MAPPED') AS product_type, c.month,
         sum(c.interest_collected) AS intr
  FROM v_coll c LEFT JOIN prod p USING (lan)
  WHERE NOT c.is_reversed AND c.month BETWEEN {{fy_start}} AND last_day({{fy_end}}) GROUP BY ALL),
y AS (
  SELECT p.branch_code, p.product_type,
         100.0 * sum(coalesce(i.intr, 0)) * 12 / nullif(sum(p.pos), 0) AS yield_pct
  FROM pos p LEFT JOIN intr i USING (branch_code, product_type, month) GROUP BY ALL),
s AS (SELECT product_type, avg(yield_pct) AS mu, stddev_samp(yield_pct) AS sd FROM y GROUP BY ALL)
SELECT y.branch_code || '|' || y.product_type AS entity_id, 'branch' AS entity_type, y.branch_code,
       round(s.mu, 2) AS expected, round(y.yield_pct, 2) AS actual,
       round((y.yield_pct - s.mu) / nullif(s.sd, 0), 2) AS difference,
       'branch interest yield more than ' || {{sd_limit}} || ' standard deviations from the product average' AS reason,
       CASE WHEN y.yield_pct > s.mu THEN 'Medium' ELSE 'Low' END AS severity
FROM y JOIN s USING (product_type)
WHERE s.sd > 0 AND abs(y.yield_pct - s.mu) > {{sd_limit}} * s.sd
