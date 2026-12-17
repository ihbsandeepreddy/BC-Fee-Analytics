-- FEF-02 Payments posted late or in catch-up lumps: receipts covering 2 or more instalments
-- after months with none, and branches whose catch-up rate is more than 2 standard deviations
-- above the branches of its state.
-- requires: collections, portfolio
-- population: SELECT count(*) FROM silver_collections
-- param sd_limit = 2
-- param min_receipts = 30
WITH r AS (
  SELECT c.receipt_id, c.lan, c.branch_code, c.collection_amount, d.disbursement_amount / 24 AS emi
  FROM v_coll c JOIN v_disb d USING (lan) WHERE NOT c.is_reversed AND NOT coalesce(c.write_off_flag, FALSE)),
st AS (SELECT DISTINCT branch_code, state FROM v_portfolio),
b AS (
  SELECT r.branch_code, any_value(st.state) AS state, count(*) AS n,
         count(*) FILTER (WHERE r.collection_amount >= 2 * r.emi) AS lumps
  FROM r LEFT JOIN st USING (branch_code) GROUP BY r.branch_code),
z AS (SELECT state, avg(100.0 * lumps / n) AS mu, stddev_samp(100.0 * lumps / n) AS sd FROM b WHERE n >= {{min_receipts}} GROUP BY ALL)
SELECT b.branch_code AS entity_id, 'branch' AS entity_type, b.branch_code, b.state,
       round(z.mu, 1) AS expected, round(100.0 * b.lumps / b.n, 1) AS actual, b.lumps,
       'catch-up receipts well above the branches of the state' AS reason, 'Medium' AS severity
FROM b JOIN z USING (state)
WHERE b.n >= {{min_receipts}} AND z.sd > 0 AND 100.0 * b.lumps / b.n > z.mu + {{sd_limit}} * z.sd
