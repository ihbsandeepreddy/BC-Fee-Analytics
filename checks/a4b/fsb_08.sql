-- FSB-08 Bank fee income with no basis: charge types not in the Bank's schedule of charges,
-- charges on loans never disbursed or already closed, waivers or refunds on charges booked in
-- the last month of a quarter, and LPF % out of line with the product.
-- requires: charges, disbursements
-- population: SELECT count(*) FROM silver_charges
-- param schedule = ['PROCESSING_FEE', 'DOCUMENTATION_CHARGE', 'STAMP_DUTY', 'LATE_PAYMENT_CHARGE']
-- param lpf_band_pct = 25
WITH last_pf AS (SELECT lan, max(month) AS last_month FROM v_portfolio GROUP BY lan),
c AS (
  SELECT c.*, d.disbursement_amount, d.product_type, l.last_month,
         d.lan IS NULL AS not_disbursed
  FROM silver_charges c LEFT JOIN silver_disbursements d USING (lan) LEFT JOIN last_pf l USING (lan)),
med AS (
  SELECT product_type, median(100.0 * charge_amount / disbursement_amount) AS m
  FROM c WHERE charge_type = 'PROCESSING_FEE' AND disbursement_amount > 0 GROUP BY ALL)
SELECT c.lan || '|' || c.charge_type || '|' || CAST(c.charge_date AS VARCHAR) AS entity_id, 'charge' AS entity_type,
       c.lan, c.charge_date AS as_on_date, c.charge_type AS actual, c.charge_amount AS amount_at_risk,
       CASE WHEN NOT list_contains({{schedule}}, c.charge_type) THEN 'charge type not in the schedule of charges'
            WHEN c.not_disbursed THEN 'charge on a loan never disbursed'
            WHEN c.charge_date > c.last_month + INTERVAL 1 MONTH THEN 'charge after the loan closed'
            WHEN month(c.charge_date) IN (3, 6, 9, 12) AND coalesce(c.waiver_amount, 0) + coalesce(c.refund_amount, 0) > 0
              THEN 'quarter-end charge later waived or refunded'
            ELSE 'LPF % of disbursement out of line with the product' END AS reason,
       CASE WHEN NOT list_contains({{schedule}}, c.charge_type) OR c.not_disbursed THEN 'High' ELSE 'Medium' END AS severity
FROM c LEFT JOIN med USING (product_type)
WHERE NOT list_contains({{schedule}}, c.charge_type) OR c.not_disbursed
   OR c.charge_date > c.last_month + INTERVAL 1 MONTH
   OR (month(c.charge_date) IN (3, 6, 9, 12) AND coalesce(c.waiver_amount, 0) + coalesce(c.refund_amount, 0) > 0)
   OR (c.charge_type = 'PROCESSING_FEE' AND c.disbursement_amount > 0
       AND abs(100.0 * c.charge_amount / c.disbursement_amount - med.m) > med.m * {{lpf_band_pct}} / 100)
