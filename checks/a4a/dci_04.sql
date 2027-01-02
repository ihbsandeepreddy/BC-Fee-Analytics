-- DCI-04 Codes with more than one name: branch, product and scheme codes whose name (or
-- state) is not the same on every row, and loan numbers used for more than one customer or
-- disbursement date. One exception per code, with the names found.
-- requires: portfolio
-- population: SELECT count(DISTINCT branch_code) + count(DISTINCT product_id) + count(DISTINCT scheme_id) FROM v_portfolio
WITH v AS MATERIALIZED (
  SELECT branch_code, branch_name, state, product_id, product_name, scheme_id, scheme_name, count(*) AS n, sum(closing_pos) AS pos
  FROM v_portfolio GROUP BY ALL),
x AS (
  SELECT 'branch_code' AS kind, branch_code AS code, 'branch_name' AS what, count(DISTINCT upper(trim(branch_name))) AS names,
         left(string_agg(DISTINCT upper(trim(branch_name)), ' / ' ORDER BY upper(trim(branch_name))), 300) AS found, sum(n) AS row_count, sum(pos) AS pos
  FROM v WHERE branch_code IS NOT NULL GROUP BY branch_code HAVING count(DISTINCT upper(trim(branch_name))) > 1
  UNION ALL
  SELECT 'branch_code' AS kind, branch_code AS code, 'state' AS what, count(DISTINCT upper(trim(state))) AS names,
         left(string_agg(DISTINCT upper(trim(state)), ' / ' ORDER BY upper(trim(state))), 300) AS found, sum(n) AS row_count, sum(pos) AS pos
  FROM v WHERE branch_code IS NOT NULL GROUP BY branch_code HAVING count(DISTINCT upper(trim(state))) > 1
  UNION ALL
  SELECT 'product_id' AS kind, product_id AS code, 'product_name' AS what, count(DISTINCT upper(trim(product_name))) AS names,
         left(string_agg(DISTINCT upper(trim(product_name)), ' / ' ORDER BY upper(trim(product_name))), 300) AS found, sum(n) AS row_count, sum(pos) AS pos
  FROM v WHERE product_id IS NOT NULL GROUP BY product_id HAVING count(DISTINCT upper(trim(product_name))) > 1
  UNION ALL
  SELECT 'scheme_id' AS kind, scheme_id AS code, 'scheme_name' AS what, count(DISTINCT upper(trim(scheme_name))) AS names,
         left(string_agg(DISTINCT upper(trim(scheme_name)), ' / ' ORDER BY upper(trim(scheme_name))), 300) AS found, sum(n) AS row_count, sum(pos) AS pos
  FROM v WHERE scheme_id IS NOT NULL GROUP BY scheme_id HAVING count(DISTINCT upper(trim(scheme_name))) > 1
  UNION ALL
  SELECT 'lan', lan, 'customer or disbursement date', count(DISTINCT (customer_id, disbursement_date)), string_agg(DISTINCT coalesce(customer_id, '(blank)') || ' ' || coalesce(CAST(disbursement_date AS VARCHAR), '(blank)'), ' / ' ORDER BY coalesce(customer_id, '(blank)') || ' ' || coalesce(CAST(disbursement_date AS VARCHAR), '(blank)')),
         count(*), sum(closing_pos)
  FROM v_portfolio SEMI JOIN (
    -- the customer as a number: lighter to compare than the text on crores of loans
    SELECT lan FROM (SELECT lan, disbursement_date, CASE WHEN customer_id IS NOT NULL THEN hash(customer_id) END AS who FROM v_portfolio WHERE lan IS NOT NULL)
    GROUP BY lan HAVING min(who) <> max(who) OR min(disbursement_date) <> max(disbursement_date)) USING (lan)
  GROUP BY lan)
SELECT CASE WHEN kind = 'lan' THEN code ELSE kind || '|' || code || '|' || what END AS entity_id,
       CASE WHEN kind = 'lan' THEN 'lan' ELSE 'code' END AS entity_type,
       CASE WHEN kind = 'lan' THEN code END AS lan, CASE WHEN kind = 'branch_code' THEN code END AS branch_code,
       1 AS expected, names AS actual, found, row_count, pos AS closing_pos_of_the_code,
       CASE WHEN kind = 'lan' THEN 'loan number used for more than one customer or disbursement date'
            ELSE replace(kind, '_', ' ') || ' with more than one ' || replace(what, '_', ' ') END AS reason,
       CASE WHEN kind = 'lan' THEN 'High' ELSE 'Medium' END AS severity
FROM x
