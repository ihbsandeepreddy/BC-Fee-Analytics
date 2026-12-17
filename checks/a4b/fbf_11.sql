-- FBF-11 Charges with nothing behind them: more than one PROCESSING_FEE per loan, charges on
-- loans not in the disbursement register, and waivers or refunds on charges booked in the last
-- month of a quarter (refunds pushed into the next quarter).
-- requires: charges, disbursements
-- population: SELECT count(*) FROM silver_charges
WITH multi AS (
  SELECT lan, count(*) AS n, sum(charge_amount) AS amt, min(charge_date) AS d FROM silver_charges
  WHERE charge_type = 'PROCESSING_FEE' GROUP BY lan HAVING count(*) > 1),
orphan AS (
  SELECT lan, count(*) AS n, sum(charge_amount) AS amt, min(charge_date) AS d FROM silver_charges
  WHERE lan NOT IN (SELECT lan FROM silver_disbursements) GROUP BY lan),
qe AS (
  SELECT lan, count(*) AS n, sum(coalesce(waiver_amount, 0) + coalesce(refund_amount, 0)) AS amt,
         min(charge_date) AS d FROM silver_charges
  WHERE month(charge_date) IN (3, 6, 9, 12) AND coalesce(waiver_amount, 0) + coalesce(refund_amount, 0) > 0
  GROUP BY lan)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, d AS as_on_date, n AS actual,
       amt * charges_share_pct() / 100 AS amount_at_risk, reason, severity
FROM (SELECT *, n || ' processing fees on one loan' AS reason, 'High' AS severity FROM multi
      UNION ALL SELECT *, 'charge on a loan not in the disbursement register', 'High' FROM orphan
      UNION ALL SELECT *, 'waiver or refund on a charge booked in a quarter-end month', 'Low' FROM qe)
