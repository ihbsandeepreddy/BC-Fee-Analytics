-- DBR-01 Shared identity clusters: customers sharing a KYC number, mobile or bank account
-- with customers of a different HOUSEHOLD_ID. Flags identifiers shared by 3 or more unrelated
-- customers, ranked by loans outstanding.
-- requires: customer_master, portfolio
-- population: SELECT count(*) FROM v_customer
-- param min_customers = 3
WITH ids AS (
  SELECT customer_id, household_id, branch_code, 'kyc' AS kind, kyc_number_masked AS v FROM v_customer
  UNION ALL SELECT customer_id, household_id, branch_code, 'mobile', mobile_number_masked FROM v_customer
  UNION ALL SELECT customer_id, household_id, branch_code, 'bank_account', bank_account_number_masked FROM v_customer),
pos AS (
  SELECT customer_id, sum(closing_pos) AS pos, count(*) AS loans, string_agg(lan, ',' ORDER BY lan) AS lans
  FROM v_portfolio WHERE month = (SELECT max(month) FROM v_portfolio) GROUP BY ALL),
cl AS (
  SELECT i.kind, i.v, count(DISTINCT i.customer_id) AS customers,
         count(DISTINCT coalesce(i.household_id, i.customer_id)) AS households,
         string_agg(DISTINCT i.customer_id, ',' ORDER BY i.customer_id) AS customer_ids,
         string_agg(DISTINCT i.branch_code, ',' ORDER BY i.branch_code) AS branch_code,
         sum(p.pos) AS pos, string_agg(p.lans, ',' ORDER BY p.lans) AS lans
  FROM ids i LEFT JOIN pos p USING (customer_id)
  WHERE i.v IS NOT NULL GROUP BY ALL)
SELECT kind || '|' || v AS entity_id, 'cluster' AS entity_type, customer_ids, lans, branch_code,
       customers AS actual, households, pos AS amount_at_risk,
       customers || ' customers in ' || households || ' households share one ' || replace(kind, '_', ' ') AS reason,
       CASE WHEN kind = 'bank_account' THEN 'High' ELSE 'Medium' END AS severity
FROM cl WHERE households >= {{min_customers}}
