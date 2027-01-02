-- DCI-12 Labels and codes in the Disbursement register.
-- requires: disbursements
-- population: SELECT count(*) FROM silver_disbursements
WITH l AS (
  SELECT 'state' AS col, state AS v, count(*) AS n FROM silver_disbursements GROUP BY ALL
  UNION ALL SELECT 'rural_urban', rural_urban, count(*) FROM silver_disbursements GROUP BY ALL
  UNION ALL SELECT 'customer_classification', customer_classification, count(*) FROM silver_disbursements GROUP BY ALL
  UNION ALL SELECT 'purpose', purpose, count(*) FROM silver_disbursements GROUP BY ALL
  UNION ALL SELECT 'scheme_name', scheme_name, count(*) FROM silver_disbursements GROUP BY ALL),
s AS (
  SELECT col, upper(regexp_replace(v, '[^A-Za-z0-9]', '', 'g')) AS k, count(*) AS n_labels, sum(n) AS loans,
         left(string_agg(v || ' (' || n || ')', ', ' ORDER BY n DESC, v), 300) AS found
  FROM l WHERE v IS NOT NULL GROUP BY ALL HAVING count(*) > 1),
b AS (
  SELECT branch_code, count(DISTINCT upper(trim(branch_name))) AS names, count(DISTINCT upper(trim(state))) AS states, count(*) AS loans,
         left(string_agg(DISTINCT upper(trim(branch_name)), ' / ' ORDER BY upper(trim(branch_name))), 300) AS name_list, left(string_agg(DISTINCT upper(trim(state)), ' / ' ORDER BY upper(trim(state))), 300) AS state_list
  FROM silver_disbursements WHERE branch_code IS NOT NULL GROUP BY ALL),
m AS (
  SELECT upper(trim(branch_name)) AS branch_name, count(DISTINCT branch_code) AS codes, count(*) AS loans,
         left(string_agg(DISTINCT branch_code, ', ' ORDER BY branch_code), 300) AS code_list
  FROM silver_disbursements WHERE branch_name IS NOT NULL AND branch_code IS NOT NULL GROUP BY ALL),
v AS (SELECT count(*) AS loans FROM silver_disbursements WHERE regexp_full_match(trim(village), '[0-9 ]+'))
SELECT 'disbursements.' || col || '|' || k AS entity_id, 'column' AS entity_type, NULL AS branch_code, 1 AS expected, n_labels AS actual, found, loans,
       'label written in more than one way' AS reason, 'Low' AS severity FROM s
UNION ALL SELECT 'branch_code|' || branch_code || '|name', 'code', branch_code, 1, names, name_list, loans, 'branch code with more than one name', 'Medium' FROM b WHERE names > 1
UNION ALL SELECT 'branch_code|' || branch_code || '|state', 'code', branch_code, 1, states, state_list, loans, 'branch code in more than one state', 'Medium' FROM b WHERE states > 1
UNION ALL SELECT 'branch_name|' || branch_name, 'code', NULL, 1, codes, code_list, loans, 'branch name under more than one branch code', 'Low' FROM m WHERE codes > 1
UNION ALL SELECT 'disbursements.village|digits', 'column', NULL, 0, loans, NULL, loans, 'village is only a number, not a name', 'Low' FROM v WHERE loans > 0
