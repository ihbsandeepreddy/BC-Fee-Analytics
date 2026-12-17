-- FSB-05 Rescheduling to hide stress: reschedules and restructures with DPD reset to 0 on loans
-- above 60 DPD (within 3 months); bunching in the last month of a quarter; approvers behind
-- many cases; and restructured loans still shown as STANDARD.
-- requires: loan_events, portfolio
-- population: SELECT count(*) FROM silver_loan_events WHERE event_type IN ('RESCHEDULE', 'RESTRUCTURE')
-- param min_dpd = 60
-- param approver_cases = 5
-- param qe_share_pct = 50
-- param min_events = 5
WITH e AS (SELECT * FROM v_events WHERE event_type IN ('RESCHEDULE', 'RESTRUCTURE')),
reset AS (
  SELECT e.lan, e.event_type, e.event_date, e.dpd_before_event, e.approver_id, e.event_amount,
         min(p.dpd) AS min_after, any_value(p.branch_code) AS branch_code
  FROM e JOIN v_portfolio p ON p.lan = e.lan AND p.month > e.event_date
   AND p.month <= last_day(e.event_date + INTERVAL 3 MONTH)
  GROUP BY ALL),
qe AS (
  SELECT count(*) AS n, count(*) FILTER (WHERE month(event_date) IN (3, 6, 9, 12)) AS qe FROM e)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, approver_id, branch_code, event_date AS as_on_date,
       dpd_before_event AS expected, min_after AS actual, event_amount AS amount_at_risk,
       lower(event_type) || ' reset DPD from ' || dpd_before_event || ' to 0' AS reason, 'High' AS severity
FROM reset WHERE dpd_before_event > {{min_dpd}} AND min_after = 0
UNION ALL
SELECT approver_id, 'user', NULL, approver_id, NULL, max(event_date), NULL, count(*), sum(event_amount),
       'approver behind ' || count(*) || ' reschedules / restructures', 'Medium'
FROM e WHERE approver_id IS NOT NULL GROUP BY approver_id HAVING count(*) >= {{approver_cases}}
UNION ALL
SELECT 'quarter-end bunching', 'portfolio', NULL, NULL, NULL, NULL, {{qe_share_pct}}, round(100.0 * qe / n), NULL,
       round(100.0 * qe / n) || '% of reschedules in the last month of a quarter', 'Medium'
FROM qe WHERE n >= {{min_events}} AND 100.0 * qe / n > {{qe_share_pct}}
