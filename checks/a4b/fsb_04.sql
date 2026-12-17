-- FSB-04 Quarter-end receipts reversed later: receipts dated in the last 5 days of a quarter
-- and reversed, on loans that would otherwise have been above 90 DPD at the quarter end.
-- requires: collections
-- population: SELECT count(*) FROM silver_collections WHERE reversal_flag
-- param last_days = 5
SELECT receipt_id AS entity_id, 'receipt' AS entity_type, lan, branch_code, receipt_date AS as_on_date,
       dpd_month_start + day(last_day(receipt_date)) AS actual, 90 AS expected,
       collection_amount AS amount_at_risk,
       'quarter-end receipt reversed; without it the loan is ' || (dpd_month_start + day(last_day(receipt_date))) || ' DPD' AS reason,
       'High' AS severity
FROM v_coll
WHERE is_reversed AND month(receipt_date) IN (3, 6, 9, 12)
  AND day(receipt_date) > day(last_day(receipt_date)) - {{last_days}}
  AND dpd_month_start + day(last_day(receipt_date)) > 90
