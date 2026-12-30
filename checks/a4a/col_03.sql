-- COL-03 Receipts that do not stick: reversed receipts dated in the last 3 days of a month,
-- and branches whose share of cash receipts in the last 3 days of the month is more than 2
-- standard deviations above the branches of its state.
-- requires: collections
-- partial: portfolio
-- population: SELECT count(*) FROM silver_collections
-- param last_days = 3
-- param sd_limit = 2
WITH st AS (SELECT DISTINCT branch_code, state FROM v_portfolio),
rev AS (
  SELECT receipt_id AS entity_id, 'receipt' AS entity_type, lan, branch_code, receipt_date AS as_on_date,
         NULL::VARCHAR AS expected, collection_mode::VARCHAR AS actual,
         collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100 AS amount_at_risk,
         'receipt in the last days of the month later reversed' AS reason,
         CASE WHEN dpd_month_start > 90 THEN 'High' ELSE 'Medium' END AS severity
  FROM v_coll
  WHERE is_reversed AND day(receipt_date) > day(last_day(receipt_date)) - {{last_days}}),
share AS (
  SELECT c.branch_code, any_value(s.state) AS state,
         100.0 * count(*) FILTER (WHERE day(c.receipt_date) > day(last_day(c.receipt_date)) - {{last_days}})
           / count(*) AS pct
  FROM v_coll c LEFT JOIN st s USING (branch_code)
  WHERE c.collection_mode = 'CASH' GROUP BY c.branch_code),
z AS (SELECT state, avg(pct) AS mu, stddev_samp(pct) AS sd FROM share GROUP BY ALL),
br AS (
  SELECT s.branch_code, 'branch', NULL, s.branch_code, NULL::DATE, round(z.mu, 1)::VARCHAR,
         round(s.pct, 1)::VARCHAR, NULL::DECIMAL(18,2),
         'cash receipts bunched in the last days of the month', 'Medium'
  FROM share s JOIN z USING (state) WHERE z.sd > 0 AND s.pct > z.mu + {{sd_limit}} * z.sd)
SELECT * FROM rev UNION ALL SELECT * FROM br
