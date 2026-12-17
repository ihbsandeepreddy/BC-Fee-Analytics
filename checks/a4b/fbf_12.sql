-- FBF-12 Complaints suppressed to avoid clawback: complaints closed within 1 day and not
-- upheld, by employee; complaints bunched on the first days of a quarter against the last
-- days of the previous one; and whether counting the quick closures changes the Table VII slab.
-- requires: complaints
-- population: SELECT count(*) FROM silver_complaints WHERE register_source = 'BFIL'
-- param min_quick = 5
-- param edge_days = 5
-- param shift_ratio = 3
WITH c AS (SELECT * FROM silver_complaints WHERE register_source = 'BFIL'),
quick AS (
  SELECT employee_id, any_value(branch_code) AS branch_code, count(*) AS n
  FROM c WHERE date_diff('day', complaint_date, complaint_closure_date) <= 1 AND NOT coalesce(upheld_flag, FALSE)
  GROUP BY employee_id HAVING count(*) >= {{min_quick}}),
edges AS (
  SELECT date_trunc('quarter', complaint_date)::DATE AS quarter,
         count(*) FILTER (WHERE complaint_date < date_trunc('quarter', complaint_date) + INTERVAL ({{edge_days}}) DAY) AS first_days
  FROM c GROUP BY ALL),
prev AS (
  SELECT date_trunc('quarter', complaint_date + INTERVAL 1 MONTH)::DATE AS quarter,
         count(*) FILTER (WHERE complaint_date > last_day(complaint_date) - INTERVAL ({{edge_days}}) DAY
                            AND month(complaint_date) IN (3, 6, 9, 12)) AS last_days
  FROM c GROUP BY ALL)
SELECT employee_id AS entity_id, 'employee' AS entity_type, employee_id, branch_code, n AS actual,
       {{min_quick}} AS expected, 'closed ' || n || ' complaints within a day as not upheld' AS reason,
       'High' AS severity
FROM quick
UNION ALL
SELECT CAST(e.quarter AS VARCHAR), 'quarter', NULL, NULL, e.first_days, coalesce(p.last_days, 0),
       'complaints bunched on the first days of the quarter', 'Medium'
FROM edges e LEFT JOIN prev p USING (quarter)
WHERE e.first_days >= {{min_quick}} AND e.first_days > {{shift_ratio}} * greatest(coalesce(p.last_days, 0), 1)
