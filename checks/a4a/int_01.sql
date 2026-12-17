-- INT-01 Principal and interest split: PRINCIPAL_COLLECTED + INTEREST_COLLECTED must equal
-- COLLECTION_AMOUNT; on written-off loans, interest above 30% of the receipt is out of line.
-- requires: collections
-- population: SELECT count(*) FROM silver_collections
-- param tolerance = 1
-- param wo_interest_share_pct = 30
SELECT receipt_id AS entity_id, 'receipt' AS entity_type, lan, branch_code, receipt_date AS as_on_date,
       collection_amount AS expected,
       coalesce(principal_collected, 0) + coalesce(interest_collected, 0) AS actual,
       coalesce(principal_collected, 0) + coalesce(interest_collected, 0) - collection_amount AS difference,
       collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100 AS amount_at_risk,
       CASE WHEN abs(coalesce(principal_collected, 0) + coalesce(interest_collected, 0)
                     - collection_amount) > {{tolerance}} THEN 'principal + interest does not add up to the receipt'
            ELSE 'interest share above ' || {{wo_interest_share_pct}} || '% on a written-off loan' END AS reason,
       CASE WHEN dpd_month_start > 90 THEN 'High' ELSE 'Medium' END AS severity,
       _row_no AS source_row_no
FROM silver_collections
WHERE abs(coalesce(principal_collected, 0) + coalesce(interest_collected, 0) - collection_amount) > {{tolerance}}
   OR (coalesce(write_off_flag, FALSE)
       AND interest_collected > collection_amount * {{wo_interest_share_pct}} / 100)
