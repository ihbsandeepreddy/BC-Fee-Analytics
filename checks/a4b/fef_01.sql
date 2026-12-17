-- FEF-01 Cash collected but not credited: complaints of 'paid but not credited' with no
-- receipt on the loan in the 30 days before the complaint; employees named in 2 or more.
-- requires: complaints, collections
-- population: SELECT count(*) FROM silver_complaints
-- param days = 30
-- param min_named = 2
WITH c AS (
  SELECT * FROM silver_complaints
  WHERE regexp_matches(lower(complaint_description), 'not credited|paid but|payment not|not recorded|not updated')),
x AS (
  SELECT c.* FROM c WHERE NOT EXISTS (
    SELECT 1 FROM v_coll r WHERE r.lan = c.lan AND NOT r.is_reversed
      AND r.receipt_date BETWEEN c.complaint_date - INTERVAL ({{days}}) DAY AND c.complaint_date))
SELECT register_source || '|' || complaint_id AS entity_id, 'complaint' AS entity_type, lan, customer_id,
       branch_code, employee_id, complaint_date AS as_on_date,
       'customer says they paid; no receipt in the ' || {{days}} || ' days before' AS reason, 'High' AS severity
FROM x
UNION ALL
SELECT employee_id, 'employee', NULL, NULL, any_value(branch_code), employee_id, max(complaint_date),
       'named in ' || count(DISTINCT complaint_id) || ' complaints of payments not credited', 'High'
FROM x WHERE employee_id IS NOT NULL GROUP BY employee_id HAVING count(DISTINCT complaint_id) >= {{min_named}}
