-- FEF-07 Write-off recoveries kept by staff: recovery rate on the written-off book by branch
-- (receipts / amount written off) far below the state, by more than the threshold, and complaints from written-off
-- customers who say they paid.
-- requires: collections, loan_events
-- population: SELECT count(*) FROM silver_loan_events WHERE event_type = 'WRITE_OFF'
-- param below_pct = 50
-- param min_written_off = 5
WITH wo AS (
  SELECT e.lan, e.event_amount, d.branch_code FROM silver_loan_events e JOIN v_disb d USING (lan)
  WHERE e.event_type = 'WRITE_OFF'),
st AS (SELECT DISTINCT branch_code, state FROM v_portfolio),
rec AS (SELECT lan, sum(collection_amount) AS amt FROM v_coll WHERE coalesce(write_off_flag, FALSE) AND NOT is_reversed GROUP BY lan),
b AS (
  SELECT w.branch_code, any_value(st.state) AS state, count(*) AS n, sum(w.event_amount) AS wo,
         coalesce(sum(r.amt), 0) AS rec
  FROM wo w LEFT JOIN rec r USING (lan) LEFT JOIN st USING (branch_code) GROUP BY w.branch_code),
s AS (SELECT state, sum(rec) / nullif(sum(wo), 0) AS rate FROM b GROUP BY ALL),
comp AS (
  SELECT c.register_source || '|' || c.complaint_id AS k, c.lan, c.branch_code, c.employee_id, c.complaint_date
  FROM silver_complaints c JOIN wo USING (lan)
  WHERE regexp_matches(lower(c.complaint_description), 'not credited|paid but|payment not|not recorded|paid cash'))
SELECT b.branch_code AS entity_id, 'branch' AS entity_type, NULL AS lan, b.branch_code, NULL AS employee_id,
       round(100 * s.rate, 2) AS expected, round(100 * b.rec / b.wo, 2) AS actual, b.wo AS amount_at_risk,
       'write-off recovery rate far below the state' AS reason, 'Medium' AS severity
FROM b JOIN s USING (state)
WHERE b.n >= {{min_written_off}} AND s.rate > 0 AND b.rec / b.wo < s.rate * {{below_pct}} / 100
  AND s.rate * b.wo - b.rec > {{threshold}}
UNION ALL
SELECT k, 'complaint', lan, branch_code, employee_id, NULL, NULL, NULL,
       'written-off customer says they paid', 'High'
FROM comp
