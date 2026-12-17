-- FBF-05 Agency collections relabelled: loans whose receipts switch from BANK_AGENCY (10%)
-- to BFIL or BFIL_AGENCY (25% to 35%), and loans switching back and forth. Only receipts
-- over 90 DPD count, as the Bank's agency only collects those.
-- requires: collections
-- population: SELECT count(DISTINCT lan) FROM silver_collections WHERE collected_by = 'BANK_AGENCY'
WITH r AS (
  SELECT lan, branch_code, receipt_date, collected_by, collection_amount, dpd_month_start,
         lag(collected_by) OVER (PARTITION BY lan ORDER BY receipt_date, receipt_id) AS prev_by
  FROM v_coll WHERE NOT is_reversed AND dpd_month_start > 90),
sw AS (
  SELECT lan, any_value(branch_code) AS branch_code, count(*) AS switches,
         min(receipt_date) AS first_switch,
         sum(collection_amount * (coll_fee_pct(dpd_month_start, collected_by) - coll_fee_pct(dpd_month_start, 'BANK_AGENCY')) / 100) AS extra
  FROM r WHERE prev_by = 'BANK_AGENCY' AND collected_by IN ('BFIL', 'BFIL_AGENCY') GROUP BY lan)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, first_switch AS as_on_date,
       'BANK_AGENCY' AS expected, 'BFIL' AS actual, switches AS difference, extra AS amount_at_risk,
       'receipts moved from the Bank''s agency to BFIL' ||
         CASE WHEN switches > 1 THEN ' (' || switches || ' times)' ELSE '' END AS reason,
       'High' AS severity
FROM sw
