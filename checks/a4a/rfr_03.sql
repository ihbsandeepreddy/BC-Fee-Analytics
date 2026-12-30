-- RFR-03 Loans leaving or re-entering the base: written-off or transferred loans still in
-- Standard AUM after the event; rescheduled or restructured loans (DPD above 0 before) whose
-- DPD is back to zero within 3 months; loans that leave the portfolio with POS, no receipt
-- and no event.
-- requires: portfolio, loan_events
-- partial: collections
-- population: SELECT count(*) FROM silver_loan_events
-- param follow_months = 3
WITH after AS (
  SELECT e.lan, e.event_type, e.event_date, e.dpd_before_event, e.approver_id, p.month, p.dpd,
         p.is_standard, p.closing_pos, p.branch_code
  FROM v_events e JOIN v_portfolio p ON p.lan = e.lan
  WHERE p.month > e.event_date AND p.month <= last_day(e.event_date + INTERVAL ({{follow_months}}) MONTH)),
still AS (
  SELECT lan, 'still in Standard AUM after ' || lower(event_type) AS reason, min(month) AS month,
         max(closing_pos) AS amt, any_value(approver_id) AS approver_id,
         any_value(branch_code) AS branch_code, 'High' AS severity
  FROM after WHERE event_type IN ('WRITE_OFF', 'TRANSFER') AND is_standard GROUP BY lan, event_type),
reset AS (
  SELECT lan, lower(event_type) || ' reset DPD to zero (was ' || dpd_before_event || ')',
         min(month), max(closing_pos), any_value(approver_id), any_value(branch_code), 'Medium'
  FROM after WHERE event_type IN ('RESCHEDULE', 'RESTRUCTURE') AND dpd_before_event > 0 AND dpd = 0
  GROUP BY lan, event_type, dpd_before_event),
seen AS (SELECT lan, max(month) AS last_month FROM v_portfolio GROUP BY lan),
gone AS (
  SELECT p.lan, 'left the portfolio with POS and no receipt or event', p.month, p.closing_pos,
         NULL, p.branch_code, 'High'
  FROM v_portfolio p JOIN seen s ON s.lan = p.lan AND s.last_month = p.month
  WHERE EXISTS (SELECT 1 FROM v_coll) AND p.month < (SELECT max(month) FROM v_portfolio) AND p.closing_pos > 0
    AND NOT coalesce(p.write_off_flag, FALSE)
    AND NOT EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = p.lan AND NOT c.is_reversed
                    AND c.month = last_day(p.month + INTERVAL 1 MONTH))
    AND NOT EXISTS (SELECT 1 FROM v_events e WHERE e.lan = p.lan))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, reason, month AS as_on_date,
       amt AS amount_at_risk, approver_id, branch_code, severity
FROM (SELECT * FROM still UNION ALL SELECT * FROM reset UNION ALL SELECT * FROM gone)
