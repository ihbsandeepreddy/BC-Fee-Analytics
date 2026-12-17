-- COL-04 Recoveries soon after write-off: days from write-off to the first recovery, and
-- recovery above the amount written off; approvers behind several such cases.
-- requires: collections, loan_events
-- population: SELECT count(*) FROM silver_loan_events WHERE event_type = 'WRITE_OFF'
-- param within_days = 30
-- param approver_cases = 3
WITH wo AS (SELECT lan, event_date, event_amount, approver_id FROM silver_loan_events WHERE event_type = 'WRITE_OFF'),
rec AS (
  SELECT w.lan, w.event_date, w.event_amount, w.approver_id, min(c.receipt_date) AS first_rec,
         sum(c.collection_amount) AS recovered
  FROM wo w JOIN v_coll c ON c.lan = w.lan AND c.receipt_date > w.event_date AND NOT c.is_reversed
  GROUP BY ALL),
hit AS (
  SELECT *, date_diff('day', event_date, first_rec) AS days FROM rec
  WHERE date_diff('day', event_date, first_rec) <= {{within_days}} OR recovered > event_amount)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, approver_id, first_rec AS as_on_date,
       event_amount AS expected, recovered AS actual, days AS difference,
       recovered * 0.35 AS amount_at_risk,
       CASE WHEN recovered > event_amount THEN 'recovered more than the amount written off'
            ELSE 'recovery ' || days || ' days after write-off' END AS reason,
       'High' AS severity
FROM hit
UNION ALL
SELECT approver_id, 'user', NULL, approver_id, NULL, NULL, count(*), NULL, NULL,
       'approver behind ' || count(*) || ' early recoveries', 'High'
FROM hit WHERE approver_id IS NOT NULL GROUP BY approver_id HAVING count(*) >= {{approver_cases}}
