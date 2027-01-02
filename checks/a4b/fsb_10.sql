-- FSB-10 Household lending limits bypassed: active loans and POS by HOUSEHOLD_ID at the
-- latest month, and several members of a household borrowing within 7 days.
-- requires: portfolio, customer_master
-- population: SELECT count(DISTINCT household_id) FROM v_customer
-- param household_pos_limit = 300000
-- param window_days = 7
-- param min_members = 3
WITH h AS (SELECT customer_id, household_id FROM v_customer WHERE household_id IS NOT NULL),
pos AS (
  SELECT h.household_id, count(DISTINCT p.customer_id) AS members, count(*) AS loans, sum(p.closing_pos) AS pos,
         string_agg(DISTINCT p.branch_code, ',' ORDER BY p.branch_code) AS branch_code
  FROM v_portfolio p JOIN h USING (customer_id)
  WHERE p.month = (SELECT max(month) FROM v_portfolio) AND NOT coalesce(p.write_off_flag, FALSE)
  GROUP BY ALL),
burst AS (
  SELECT h.household_id, d.disbursement_date,
         (SELECT count(DISTINCT d2.customer_id) FROM v_disb d2 JOIN h h2 ON h2.customer_id = d2.customer_id
           WHERE h2.household_id = h.household_id
             AND d2.disbursement_date BETWEEN d.disbursement_date AND d.disbursement_date + INTERVAL ({{window_days}}) DAY) AS members
  FROM v_disb d JOIN h USING (customer_id))
SELECT household_id AS entity_id, 'customer_group' AS entity_type, branch_code, {{household_pos_limit}} AS expected,
       pos AS actual, pos - {{household_pos_limit}} AS difference, pos AS amount_at_risk,
       members || ' members, ' || loans || ' loans: household POS above the limit' AS reason, 'High' AS severity
FROM pos WHERE pos > {{household_pos_limit}}
UNION ALL
SELECT household_id || '|' || CAST(min(disbursement_date) AS VARCHAR), 'customer_group', NULL, NULL, max(members),
       NULL, NULL, max(members) || ' household members borrowed within ' || {{window_days}} || ' days', 'Medium'
FROM burst WHERE members >= {{min_members}} GROUP BY household_id
