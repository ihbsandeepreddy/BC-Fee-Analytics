-- FSB-06 Write-offs and transfers timed for quarter end: share in the last month of each
-- quarter; write-offs of loans below 180 DPD or with receipts in the 3 months before; and
-- transferred loans that reappear in the portfolio.
-- requires: loan_events, portfolio
-- population: SELECT count(*) FROM silver_loan_events WHERE event_type IN ('WRITE_OFF', 'TRANSFER')
-- param min_dpd = 180
-- param qe_share_pct = 50
-- param min_events = 5
WITH e AS (SELECT * FROM v_events WHERE event_type IN ('WRITE_OFF', 'TRANSFER')),
early AS (
  SELECT lan, event_type, event_date, event_amount, dpd_before_event, approver_id,
         CASE WHEN event_type = 'WRITE_OFF' AND dpd_before_event < {{min_dpd}}
                THEN 'written off at ' || dpd_before_event || ' DPD'
              ELSE 'written off although paying in the 3 months before' END AS reason
  FROM e
  WHERE event_type = 'WRITE_OFF'
    AND (dpd_before_event < {{min_dpd}}
         OR EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = e.lan AND NOT c.is_reversed
                    AND c.receipt_date BETWEEN e.event_date - INTERVAL 90 DAY AND e.event_date))),
back AS (
  SELECT e.lan, e.event_type, e.event_date, e.event_amount, e.dpd_before_event, e.approver_id,
         'transferred loan reappears in the portfolio' AS reason
  FROM e WHERE event_type = 'TRANSFER'
    AND EXISTS (SELECT 1 FROM v_portfolio p WHERE p.lan = e.lan AND p.month > last_day(e.event_date + INTERVAL 1 MONTH))),
qe AS (
  SELECT event_type, count(*) AS n, count(*) FILTER (WHERE month(event_date) IN (3, 6, 9, 12)) AS q
  FROM e GROUP BY ALL)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, approver_id, event_date AS as_on_date,
       dpd_before_event AS actual, event_amount AS amount_at_risk, reason, 'High' AS severity
FROM (SELECT * FROM early UNION ALL SELECT * FROM back)
UNION ALL
SELECT event_type || '|quarter end', 'portfolio', NULL, NULL, NULL, round(100.0 * q / n), NULL,
       round(100.0 * q / n) || '% of ' || lower(event_type) || 's in the last month of a quarter', 'Medium'
FROM qe WHERE n >= {{min_events}} AND 100.0 * q / n > {{qe_share_pct}}
