-- FEF-06 Receipts reversed and not reposted: reversed receipts with no new receipt of the
-- same amount on the loan within 7 days, and branches whose reversal rate is more than 2
-- standard deviations above the branches of its state.
-- requires: collections
-- partial: portfolio
-- population: SELECT count(*) FROM silver_collections WHERE reversal_flag
-- param days = 7
-- param sd_limit = 2
WITH rev AS (
  SELECT r.* FROM v_coll r WHERE r.is_reversed AND NOT EXISTS (
    SELECT 1 FROM v_coll n WHERE n.lan = r.lan AND NOT n.is_reversed AND n.collection_amount = r.collection_amount
      AND n.receipt_date BETWEEN r.receipt_date AND r.receipt_date + INTERVAL ({{days}}) DAY)),
st AS (SELECT DISTINCT branch_code, state FROM v_portfolio),
b AS (
  SELECT c.branch_code, any_value(st.state) AS state, 100.0 * count(*) FILTER (WHERE c.is_reversed) / count(*) AS pct
  FROM v_coll c LEFT JOIN st USING (branch_code) GROUP BY c.branch_code),
z AS (SELECT state, avg(pct) AS mu, stddev_samp(pct) AS sd FROM b GROUP BY ALL)
SELECT receipt_id AS entity_id, 'receipt' AS entity_type, lan, branch_code, receipt_date AS as_on_date,
       collection_amount AS amount_at_risk, collection_mode AS actual,
       'reversed ' || lower(coalesce(collection_mode, '')) || ' receipt not reposted within ' || {{days}} || ' days' AS reason,
       CASE WHEN collection_mode = 'CASH' THEN 'High' ELSE 'Medium' END AS severity
FROM rev
UNION ALL
SELECT b.branch_code, 'branch', NULL, b.branch_code, NULL, NULL, round(b.pct, 2)::VARCHAR,
       'reversal rate well above the branches of the state', 'Medium'
FROM b JOIN z USING (state) WHERE z.sd > 0 AND b.pct > z.mu + {{sd_limit}} * z.sd AND b.pct > 0
