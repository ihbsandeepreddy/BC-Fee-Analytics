-- DBR-06 Common people behind outliers: APPROVER_ID, AGENT_ID and EMPLOYEE_ID collected from
-- every exception of this run; flags a person who appears in 2 or more sections.
-- requires: portfolio
-- population: SELECT count(*) FROM v_run_exceptions
-- param min_sections = 2
WITH p AS (
  SELECT check_ref, split_part(check_ref, '-', 1) AS section, 'approver' AS role,
         json_extract_string(details, '$.approver_id') AS person FROM v_run_exceptions
  UNION ALL SELECT check_ref, split_part(check_ref, '-', 1), 'agent', json_extract_string(details, '$.agent_id') FROM v_run_exceptions
  UNION ALL SELECT check_ref, split_part(check_ref, '-', 1), 'employee', json_extract_string(details, '$.employee_id') FROM v_run_exceptions
  UNION ALL SELECT check_ref, split_part(check_ref, '-', 1), entity_type, entity_id FROM v_run_exceptions
    WHERE entity_type IN ('user', 'agent', 'employee'))
SELECT person AS entity_id, 'user' AS entity_type, any_value(role) AS role,
       count(DISTINCT section) AS actual, {{min_sections}} AS expected, count(*) AS exceptions,
       string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS refs,
       'appears in ' || count(DISTINCT section) || ' sections: ' || string_agg(DISTINCT check_ref, ', ' ORDER BY check_ref) AS reason,
       CASE WHEN count(DISTINCT section) >= 3 THEN 'High' ELSE 'Medium' END AS severity
FROM p WHERE person IS NOT NULL AND check_ref NOT IN ('DBR-05', 'DBR-06')
  AND split_part(check_ref, '-', 1) IN ('DCI', 'CRC', 'DTL', 'ATC', 'RFR', 'INT', 'NPA', 'COL', 'DBR', 'CTT')
GROUP BY person HAVING count(DISTINCT section) >= {{min_sections}}
