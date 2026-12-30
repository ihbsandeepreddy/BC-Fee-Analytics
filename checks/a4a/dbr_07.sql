-- DBR-07 Many loans to one borrower: customers with min_loans or more live loans, loans of the
-- same amount on the same day, and loans disbursed after another loan was tagged NPA.
-- requires: portfolio
-- needs: portfolio.customer_id
-- population: SELECT count(DISTINCT customer_id) FROM v_portfolio WHERE is_live
-- param min_loans = 5
WITH b AS (
  SELECT customer_id, lan, branch_code, disbursement_date, disbursement_amount, closing_pos, npa_tagging_date, dpd
  FROM v_portfolio
  WHERE is_live AND closing_pos > 0 AND customer_id IS NOT NULL AND month = (SELECT max(month) FROM v_months)),
-- customers with one loan are left out first: on a full book they are most of it
k AS (SELECT customer_id FROM b GROUP BY customer_id HAVING count(*) > 1),
l AS MATERIALIZED (
  SELECT customer_id, lan, any_value(branch_code) AS branch_code, any_value(disbursement_date) AS dd,
         any_value(disbursement_amount) AS amt, sum(closing_pos) AS pos, min(npa_tagging_date) AS tag, max(dpd) AS dpd
  FROM b SEMI JOIN k USING (customer_id) GROUP BY customer_id, lan),
c0 AS (
  SELECT customer_id, count(*) AS n, sum(pos) AS pos, any_value(branch_code) AS branch_code, max(dpd) AS dpd, min(tag) AS tag, max(dd) AS last_dd
  FROM l GROUP BY customer_id HAVING count(*) >= {{min_loans}} OR max(dd) > min(tag)),
c AS (
  SELECT c0.*, x.lans FROM c0 JOIN (
    SELECT customer_id, string_agg(lan, ',' ORDER BY dd) AS lans FROM l SEMI JOIN c0 USING (customer_id) GROUP BY customer_id) x USING (customer_id)),
s0 AS (
  SELECT customer_id, dd, amt, count(*) AS n, sum(pos) AS pos, any_value(branch_code) AS branch_code
  FROM l GROUP BY customer_id, dd, amt HAVING count(*) > 1),
s AS (
  SELECT s0.*, x.lans FROM s0 JOIN (
    SELECT customer_id, dd, amt, string_agg(lan, ',' ORDER BY lan) AS lans FROM l SEMI JOIN s0 USING (customer_id) GROUP BY ALL) x
    ON x.customer_id = s0.customer_id AND x.dd IS NOT DISTINCT FROM s0.dd AND x.amt IS NOT DISTINCT FROM s0.amt)
SELECT 'customer|' || customer_id AS entity_id, 'customer' AS entity_type, customer_id, NULL AS lan, branch_code, lans, NULL::DATE AS disbursement_date,
       1 AS expected, n AS actual, pos AS amount_at_risk, n || ' live loans to one customer' AS reason,
       CASE WHEN dpd > 90 THEN 'High' ELSE 'Medium' END AS severity
FROM c WHERE n >= {{min_loans}}
UNION ALL
SELECT 'same_day|' || customer_id || '|' || dd, 'customer', customer_id, NULL, branch_code, lans, dd, 1, n, pos,
       'loans of the same amount to one customer on the same day', 'High' FROM s
UNION ALL
SELECT l.lan, 'lan', l.customer_id, l.lan, l.branch_code, c.lans, l.dd, NULL, NULL, l.pos,
       'loan disbursed after another loan of the customer was tagged NPA', 'High'
FROM l JOIN c USING (customer_id)
WHERE l.dd > c.tag AND EXISTS (
  SELECT 1 FROM l o SEMI JOIN c ON c.customer_id = o.customer_id WHERE o.customer_id = l.customer_id AND o.lan <> l.lan AND o.tag < l.dd)
