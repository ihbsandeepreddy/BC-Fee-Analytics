-- CTT-04 Hindsight on estimates: each month's first estimate (ESTIMATE lines) against the fee
-- finally booked; flags streams where the estimate was above the final in at least 80% of
-- months (one-way bias), and a missing provision for the March quarter clawback.
-- requires: fee_ledger, complaints, customer_master
-- population: SELECT count(*) FROM silver_fee_ledger WHERE entry_type = 'ESTIMATE'
-- param bias_pct = 80
-- param min_months = 6
WITH est AS (
  SELECT last_day(fee_month) AS fee_month, fee_code, sum(fee_amount) AS estimate
  FROM silver_fee_ledger WHERE entry_type = 'ESTIMATE' GROUP BY ALL),
j AS (
  SELECT e.fee_code, e.fee_month, e.estimate, b.booked_fee
  FROM est e JOIN v_fee_booked b USING (fee_month, fee_code)),
bias AS (
  SELECT fee_code, count(*) AS months, count(*) FILTER (WHERE estimate > booked_fee) AS high,
         sum(estimate - booked_fee) AS over
  FROM j GROUP BY ALL),
claw AS (
  SELECT r.quarter, r.deduction_pct, r.complaints_pct,
         (SELECT sum(recomputed_fee) FROM v_fee_recomputed f
           WHERE date_trunc('quarter', f.fee_month) = r.quarter AND f.fee_code <> 'F9') AS fees
  FROM v_complaint_rate r WHERE r.quarter = date_trunc('quarter', {{fy_end}})::DATE)
SELECT fee_code AS entity_id, 'stream' AS entity_type, months AS population,
       round(100.0 * high / months) || '% of months' AS actual, '< ' || {{bias_pct}} || '%' AS expected,
       over AS amount_at_risk, 'estimates above the final fee in most months (one-way bias)' AS reason,
       'Medium' AS severity
FROM bias WHERE months >= {{min_months}} AND 100.0 * high / months >= {{bias_pct}}
UNION ALL
SELECT 'F9|' || CAST(quarter AS VARCHAR), 'quarter', NULL, 'no provision',
       round(fees * deduction_pct / 100, 2)::VARCHAR, fees * deduction_pct / 100,
       'March quarter clawback (' || complaints_pct || '% complaints) not provided for', 'High'
FROM claw
WHERE deduction_pct > 0 AND NOT EXISTS (
  SELECT 1 FROM silver_fee_ledger g WHERE g.fee_code = 'F9'
    AND last_day(g.fee_month) = last_day(claw.quarter + INTERVAL 3 MONTH))
