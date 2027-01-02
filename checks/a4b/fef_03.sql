-- FEF-03 Loans paid into shared accounts: one bank account or mobile linked to 3 or more
-- customers of different households (genuine families removed with HOUSEHOLD_ID), with any
-- complaint of 'loan not taken' on those customers.
-- requires: customer_master, disbursements
-- population: SELECT count(*) FROM v_customer
-- param min_customers = 3
WITH ids AS (
  SELECT customer_id, household_id, branch_code, 'bank_account' AS kind, bank_account_number_masked AS v FROM v_customer
  UNION ALL SELECT customer_id, household_id, branch_code, 'mobile', mobile_number_masked FROM v_customer),
g AS (
  SELECT kind, v, count(DISTINCT coalesce(household_id, customer_id)) AS households,
         list(DISTINCT customer_id) AS customers, string_agg(DISTINCT branch_code, ',' ORDER BY branch_code) AS branch_code
  FROM ids WHERE v IS NOT NULL GROUP BY ALL HAVING count(DISTINCT coalesce(household_id, customer_id)) >= {{min_customers}}),
loans AS (
  SELECT g.kind, g.v, sum(d.disbursement_amount) AS amt, string_agg(d.lan, ',' ORDER BY d.lan) AS lans
  FROM g JOIN v_disb d ON list_contains(g.customers, d.customer_id) GROUP BY ALL),
comp AS (
  SELECT g.kind, g.v, count(*) AS n FROM g JOIN silver_complaints c ON list_contains(g.customers, c.customer_id)
  WHERE regexp_matches(lower(c.complaint_description), 'loan not taken|did not take|never took') GROUP BY ALL)
SELECT g.kind || '|' || g.v AS entity_id, 'cluster' AS entity_type, g.branch_code, array_to_string(g.customers, ',') AS customer_ids,
       l.lans, g.households AS actual, l.amt AS amount_at_risk,
       g.households || ' unrelated customers share one ' || replace(g.kind, '_', ' ')
         || CASE WHEN coalesce(c.n, 0) > 0 THEN '; complaints of loan not taken' ELSE '' END AS reason,
       CASE WHEN coalesce(c.n, 0) > 0 OR g.kind = 'bank_account' THEN 'High' ELSE 'Medium' END AS severity
FROM g LEFT JOIN loans l USING (kind, v) LEFT JOIN comp c USING (kind, v)
