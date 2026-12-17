-- FEF-09 Employees with repeat complaints: complaints by EMPLOYEE_ID over the year in both
-- registers (one count per complaint), with the upheld rate; flags 3 or more complaints, and
-- any upheld complaint of bribe or harassment.
-- requires: complaints
-- population: SELECT count(DISTINCT employee_id) FROM silver_complaints
-- param min_complaints = 3
WITH c AS (
  SELECT employee_id, any_value(employee_name) AS employee_name, any_value(branch_code) AS branch_code,
         complaint_date, customer_id, max(upheld_flag::INT) AS upheld,
         max(regexp_matches(lower(complaint_description), 'bribe|harass|abus|threat')::INT) AS serious
  FROM silver_complaints WHERE employee_id IS NOT NULL
  GROUP BY employee_id, complaint_date, customer_id)
SELECT employee_id AS entity_id, 'employee' AS entity_type, employee_id, any_value(branch_code) AS branch_code,
       count(*) AS actual, {{min_complaints}} AS expected, sum(upheld) AS upheld,
       CASE WHEN sum(upheld * serious) > 0 THEN 'upheld complaint of bribe or harassment'
            ELSE count(*) || ' complaints, ' || sum(upheld) || ' upheld' END AS reason,
       CASE WHEN sum(upheld * serious) > 0 OR sum(upheld) >= 2 THEN 'High' ELSE 'Medium' END AS severity
FROM c GROUP BY employee_id
HAVING count(*) >= {{min_complaints}} OR sum(upheld * serious) > 0
