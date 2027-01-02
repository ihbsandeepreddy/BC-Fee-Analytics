-- DCI-09 Branch details changed.
-- requires: portfolio
-- months: 2
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio
WITH b AS (
  SELECT month, branch_code, mode(upper(trim(branch_name)) ORDER BY upper(trim(branch_name))) AS branch_name, mode(upper(trim(state)) ORDER BY upper(trim(state))) AS state, sum(closing_pos) FILTER (WHERE is_live) AS pos
  FROM v_portfolio WHERE branch_code IS NOT NULL GROUP BY ALL)
SELECT b.branch_code || '|' || CAST(b.month AS VARCHAR) AS entity_id, 'branch' AS entity_type, b.branch_code, b.month AS as_on_date, m.prev_month AS compared_with,
       concat_ws(', ', p.branch_name, p.state) AS expected, concat_ws(', ', b.branch_name, b.state) AS actual, b.pos AS amount_at_risk,
       CASE WHEN b.state <> p.state THEN 'branch moved to another state' ELSE 'branch has another name' END AS reason,
       CASE WHEN b.state <> p.state THEN 'Medium' ELSE 'Low' END AS severity
FROM b JOIN v_months m ON m.month = b.month JOIN b p ON p.month = m.prev_month AND p.branch_code = b.branch_code
WHERE b.branch_name <> p.branch_name OR b.state <> p.state
