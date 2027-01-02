-- ATC-14 Loan size and exposure to one borrower: live MFI loans (or loans with no product mapped)
-- above limit_amount, and customers whose live loans together are above it.
-- requires: portfolio
-- needs: portfolio.disbursement_amount
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param limit_amount = 200000
WITH b AS NOT MATERIALIZED (
  SELECT lan, customer_id, branch_code, month, disbursement_amount, closing_pos, _row_no FROM v_portfolio WHERE is_live AND coalesce(product_type, 'MFI') = 'MFI' AND month = (SELECT max(month) FROM v_months)),
-- only loans that can be above the limit, alone or with the customer's others, go on
k AS (
  SELECT customer_id FROM b WHERE customer_id IS NOT NULL GROUP BY customer_id
  HAVING count(*) > 1 AND sum(greatest(closing_pos, 0)) > {{limit_amount}}),
w AS (SELECT lan FROM b WHERE disbursement_amount > {{limit_amount}} OR customer_id IN (FROM k)),
l AS (
  SELECT * EXCLUDE (_row_no) FROM b WHERE lan IN (FROM w)
  QUALIFY row_number() OVER (PARTITION BY lan ORDER BY _row_no) = 1)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, month AS as_on_date, 1 AS loans, NULL AS lans,
       {{limit_amount}} AS expected, disbursement_amount AS actual, disbursement_amount - {{limit_amount}} AS difference, closing_pos AS amount_at_risk,
       'loan above the limit' AS reason, 'Medium' AS severity
FROM l WHERE disbursement_amount > {{limit_amount}}
UNION ALL
SELECT 'customer|' || customer_id, 'customer', NULL, customer_id, any_value(branch_code), max(month), count(*), string_agg(lan, ',' ORDER BY lan),
       {{limit_amount}}, sum(closing_pos), sum(closing_pos) - {{limit_amount}}, sum(closing_pos), 'customer''s live loans together above the limit', 'Medium'
FROM l WHERE customer_id IS NOT NULL GROUP BY customer_id HAVING count(*) > 1 AND sum(closing_pos) > {{limit_amount}}
