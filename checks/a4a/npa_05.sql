-- NPA-05 Tranches just inside a better slab: tranches within 0.10 points below a Table I
-- cut-off at month end. Recomputes the 90+DPD % adding back loans written off, rescheduled,
-- restructured or transferred in the last 10 days of the month; flags tranches whose slab
-- holds only because of those non-cash items (loans no longer counted above 90 DPD).
-- requires: portfolio, loan_events
-- population: SELECT count(*) FROM v_tranche
-- param band = 0.10
-- param last_days = 10
WITH near AS (
  SELECT * FROM v_tranche
  WHERE dpd90_pct IS NOT NULL
    AND dpd90_pct < 5 AND ceil(dpd90_pct) - dpd90_pct BETWEEN 0.0001 AND {{band}}),
ev AS (
  SELECT coalesce(d.product_type, 'NOT MAPPED') AS product_type,
         coalesce(d.branch_code, '(blank)') AS branch_code, d.tranche, e.month, sum(e.event_amount) AS amt, count(*) AS n,
         string_agg(DISTINCT e.approver_id, ',' ORDER BY e.approver_id) AS approver_id
  FROM v_events e JOIN v_disb d USING (lan)
  WHERE NOT EXISTS (SELECT 1 FROM v_portfolio p WHERE p.lan = e.lan AND p.month = e.month AND p.dpd > 90)
    AND e.event_type IN ('WRITE_OFF', 'RESCHEDULE', 'RESTRUCTURE', 'TRANSFER')
    AND day(e.event_date) > day(last_day(e.event_date)) - {{last_days}}
  GROUP BY ALL)
SELECT n.product_type || '|' || n.tranche_id || '|' || CAST(n.month AS VARCHAR) AS entity_id,
       'tranche' AS entity_type, n.month AS as_on_date, n.slab AS actual,
       perf_slab(100.0 * (n.pos_90 + e.amt) / n.disbursed) AS expected, n.dpd90_pct,
       round(100.0 * (n.pos_90 + e.amt) / n.disbursed, 4) AS dpd90_pct_without_events,
       n.branch_code, e.n AS late_events, e.approver_id,
       n.avg_std * (n.perf_pct - perf_fee_pct(100.0 * (n.pos_90 + e.amt) / n.disbursed)) / 100 * n.days / 365 AS amount_at_risk,
       'slab holds only because of write-offs or rescheduling in the last days of the month' AS reason,
       'High' AS severity
FROM near n JOIN ev e ON e.product_type = n.product_type AND e.branch_code = n.branch_code
  AND e.tranche = n.tranche AND e.month = n.month
WHERE perf_slab(100.0 * (n.pos_90 + e.amt) / n.disbursed) > n.slab
