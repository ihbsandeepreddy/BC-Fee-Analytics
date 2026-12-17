-- ATC-11 Complaint clawback (Table VII): complaints % = complaints in the quarter (both
-- registers, no duplicates) / customers at the start of the quarter including the write-off
-- pool. The deduction % x the quarter's fees should be taken in the month after the quarter.
-- requires: complaints, customer_master, fee_ledger
-- population: SELECT count(*) FROM v_complaint_rate
WITH q AS (
  SELECT r.quarter, r.complaints, r.customers, r.complaints_pct, r.slab, r.deduction_pct,
         last_day(r.quarter + INTERVAL 3 MONTH) AS deduct_month
  FROM v_complaint_rate r
  WHERE r.quarter BETWEEN {{fy_start}} AND {{fy_end}}),
fees AS (
  SELECT date_trunc('quarter', fee_month)::DATE AS quarter, sum(booked_fee) AS fees
  FROM v_fee_booked WHERE fee_code <> 'F9' GROUP BY ALL)
SELECT CAST(q.quarter AS VARCHAR) || '|F9' AS entity_id, 'quarter' AS entity_type,
       q.deduct_month AS as_on_date, q.complaints, q.customers, q.complaints_pct, q.slab,
       round(-1 * f.fees * q.deduction_pct / 100, 2) AS expected,
       coalesce(b.booked_fee, 0) AS actual,
       round(coalesce(b.booked_fee, 0) + f.fees * q.deduction_pct / 100, 2) AS difference,
       abs(round(coalesce(b.booked_fee, 0) + f.fees * q.deduction_pct / 100, 2)) AS amount_at_risk,
       CASE WHEN b.booked_fee IS NULL AND q.deduction_pct > 0 THEN 'clawback due but not deducted'
            ELSE 'clawback deducted differs from Table VII' END AS reason,
       CASE WHEN coalesce(b.booked_fee, 0) + f.fees * q.deduction_pct / 100 > 0 THEN 'High'
            ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report
FROM q JOIN fees f ON f.quarter = q.quarter
LEFT JOIN v_fee_booked b ON b.fee_month = q.deduct_month AND b.fee_code = 'F9'
WHERE abs(coalesce(b.booked_fee, 0) + f.fees * q.deduction_pct / 100) > {{threshold}} / 10
