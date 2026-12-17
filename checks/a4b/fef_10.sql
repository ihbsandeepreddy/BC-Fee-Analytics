-- FEF-10 Same people behind the red flags: APPROVER_ID, AGENT_ID and EMPLOYEE_ID from every
-- A4B exception of this run; flags a person in 2 or more tests or in more than one category.
-- Take these to the engagement partner the same day.
-- requires: complaints
-- population: SELECT count(*) FROM v_run_exceptions
-- param min_tests = 2
WITH p AS (
  SELECT check_ref, json_extract_string(details, '$.approver_id') AS person FROM v_run_exceptions
  UNION ALL SELECT check_ref, json_extract_string(details, '$.agent_id') FROM v_run_exceptions
  UNION ALL SELECT check_ref, json_extract_string(details, '$.employee_id') FROM v_run_exceptions
  UNION ALL SELECT check_ref, split_part(entity_id, '|', 1) FROM v_run_exceptions
    WHERE entity_type IN ('user', 'agent', 'employee'))
SELECT person AS entity_id, 'user' AS entity_type, count(DISTINCT check_ref) AS actual,
       count(DISTINCT split_part(check_ref, '-', 1)) AS categories,
       string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS refs,
       'in ' || count(DISTINCT check_ref) || ' fraud tests: ' || string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS reason,
       CASE WHEN count(DISTINCT split_part(check_ref, '-', 1)) > 1 THEN 'High' ELSE 'Medium' END AS severity
FROM p
WHERE person IS NOT NULL AND split_part(check_ref, '-', 1) IN ('FBF', 'FSB', 'FEF') AND check_ref <> 'FEF-10'
GROUP BY person
HAVING count(DISTINCT check_ref) >= {{min_tests}} OR count(DISTINCT split_part(check_ref, '-', 1)) > 1
