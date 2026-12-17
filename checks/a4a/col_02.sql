-- COL-02 Waiting for day 91: DPD on the day of each receipt (DPD at the start of the month +
-- day of the month). Flags branches where receipts just after a fee threshold (91-100, 181-190,
-- 361-370 DPD) are more than twice those just before it (81-90, 171-180, 351-360).
-- requires: collections
-- population: SELECT count(*) FROM silver_collections WHERE dpd_month_start > 60
-- param ratio = 2
-- param min_after = 5
WITH r AS (
  SELECT branch_code, dpd_month_start + day(receipt_date) AS dpd_day, collection_amount
  FROM v_coll WHERE NOT is_reversed AND dpd_month_start IS NOT NULL),
b AS (
  SELECT branch_code, t.cut,
         count(*) FILTER (WHERE dpd_day BETWEEN t.cut - 9 AND t.cut) AS before_n,
         count(*) FILTER (WHERE dpd_day BETWEEN t.cut + 1 AND t.cut + 10) AS after_n,
         sum(collection_amount) FILTER (WHERE dpd_day BETWEEN t.cut + 1 AND t.cut + 10) AS after_amt
  FROM r CROSS JOIN (SELECT unnest([90, 180, 360]) AS cut) t GROUP BY ALL)
SELECT branch_code || '|' || cut AS entity_id, 'branch' AS entity_type, branch_code,
       before_n AS expected, after_n AS actual, after_n - before_n AS difference,
       after_amt * 0.25 AS amount_at_risk,
       'receipts jump just after ' || cut || ' DPD' AS reason, 'Medium' AS severity
FROM b WHERE after_n >= {{min_after}} AND after_n > {{ratio}} * greatest(before_n, 1)
