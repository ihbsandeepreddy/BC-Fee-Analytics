-- DBR-07 Many loans to one borrower: customers with min_loans or more live loans, loans of the
-- same amount on the same day, and loans disbursed after another loan was tagged NPA.
-- requires: portfolio
-- needs: portfolio.customer_id
-- population: SELECT count(DISTINCT customer_id) FROM v_portfolio WHERE is_live
-- param min_loans = 5
WITH l AS (
  SELECT customer_id, lan, any_value(branch_code) AS branch_code, any_value(disbursement_date) AS dd,
         any_value(disbursement_amount) AS amt, sum(closing_pos) AS pos, min(npa_tagging_date) AS tag, max(dpd) AS dpd
  FROM v_portfolio
  WHERE is_live AND closing_pos > 0 AND customer_id IS NOT NULL AND month = (SELECT max(month) FROM v_portfolio)
  GROUP BY customer_id, lan),
c AS (
  SELECT customer_id, count(*) AS n, sum(pos) AS pos, any_value(branch_code) AS branch_code, max(dpd) AS dpd, min(tag) AS tag,
         string_agg(lan, ',' ORDER BY dd) AS lans
  FROM l GROUP BY customer_id HAVING count(*) > 1),
s AS (
  SELECT customer_id, dd, amt, count(*) AS n, sum(pos) AS pos, any_value(branch_code) AS branch_code, string_agg(lan, ',' ORDER BY lan) AS lans
  FROM l GROUP BY customer_id, dd, amt HAVING count(*) > 1)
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
WHERE l.dd > c.tag AND EXISTS (SELECT 1 FROM l o WHERE o.customer_id = l.customer_id AND o.lan <> l.lan AND o.tag < l.dd)
