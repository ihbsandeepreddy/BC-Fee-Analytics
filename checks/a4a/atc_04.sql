-- ATC-04 Share of LPF and other charges (F4): 50% of CHARGE_AMOUNT less waivers and refunds
-- (GST excluded) compared with the booked F4 fee by month; charge types the contract does not
-- name; and LPF % of disbursement that is not steady within a product.
-- requires: charges, fee_ledger
-- population: SELECT count(*) FROM silver_charges
-- param contract_charge_types = ['PROCESSING_FEE', 'DOCUMENTATION_CHARGE', 'STAMP_DUTY', 'LATE_PAYMENT_CHARGE']
-- param lpf_band_pct = 25
WITH cmp AS (
  SELECT CAST(fee_month AS VARCHAR) || '|F4' AS entity_id, 'stream_month' AS entity_type,
         fee_month AS as_on_date, NULL AS lan, recomputed_fee::VARCHAR AS expected,
         booked_fee::VARCHAR AS actual, difference, abs(difference) AS amount_at_risk,
         'booked F4 fee differs from 50% of net charges' AS reason,
         CASE WHEN difference > 0 THEN 'High' ELSE 'Medium' END AS severity
  FROM v_fee_compare
  WHERE fee_code = 'F4' AND fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
    AND abs(difference) > {{threshold}}),
types AS (
  SELECT lan AS entity_id, 'lan' AS entity_type, last_day(charge_date), lan,
         'contract charge type'::VARCHAR, charge_type::VARCHAR, NULL::DECIMAL(18,2),
         charge_amount * charges_share_pct() / 100,
         'charge type not named in the contract: ' || charge_type, 'High'
  FROM silver_charges WHERE NOT list_contains({{contract_charge_types}}, charge_type)),
lpf AS (
  SELECT c.lan, d.product_type, 100.0 * c.charge_amount / nullif(d.disbursement_amount, 0) AS pct,
         c.charge_date, c.charge_amount
  FROM silver_charges c JOIN v_disb d ON d.lan = c.lan WHERE c.charge_type = 'PROCESSING_FEE'),
med AS (SELECT product_type, median(pct) AS m FROM lpf GROUP BY ALL),
band AS (
  SELECT l.lan, 'lan', last_day(l.charge_date), l.lan, round(m.m, 4)::VARCHAR, round(l.pct, 4)::VARCHAR,
         NULL::DECIMAL(18,2), l.charge_amount * charges_share_pct() / 100,
         'LPF % of disbursement out of line with the product (' || l.product_type || ')', 'Medium'
  FROM lpf l JOIN med m USING (product_type)
  WHERE abs(l.pct - m.m) > m.m * {{lpf_band_pct}} / 100)
SELECT * FROM cmp UNION ALL SELECT * FROM types UNION ALL SELECT * FROM band
