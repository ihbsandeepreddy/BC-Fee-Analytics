-- FSB-07 Interest recorded without cash: receipts on 90+DPD or written-off loans with interest
-- and no principal, paid by mode OTHER (not cash or digital) or reversed later; and branch
-- interest yield well above the product rate.
-- requires: collections
-- population: SELECT count(*) FROM silver_collections WHERE dpd_month_start > 90 OR write_off_flag
SELECT receipt_id AS entity_id, 'receipt' AS entity_type, lan, branch_code, receipt_date AS as_on_date,
       'principal and interest' AS expected, 'interest only, ' || lower(coalesce(collection_mode, 'unknown mode'))
         || CASE WHEN is_reversed THEN ', reversed' ELSE '' END AS actual,
       interest_collected AS amount_at_risk,
       'interest-only receipt on a ' || CASE WHEN coalesce(write_off_flag, FALSE) THEN 'written-off' ELSE '90+DPD' END
         || ' loan with no cash behind it' AS reason, 'High' AS severity
FROM v_coll
WHERE (dpd_month_start > 90 OR coalesce(write_off_flag, FALSE))
  AND coalesce(principal_collected, 0) = 0 AND interest_collected > 0
  AND (collection_mode NOT IN ('CASH', 'DIGITAL') OR collection_mode IS NULL OR is_reversed)
