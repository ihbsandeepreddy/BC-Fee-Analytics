-- COL-01 DPD bucket agrees to the portfolio: each receipt's DPD_MONTH_START and DPD_BUCKET
-- against the DPD of the loan in the previous month-end portfolio file.
-- requires: collections, portfolio
-- population: SELECT count(*) FROM silver_collections
SELECT c.receipt_id AS entity_id, 'receipt' AS entity_type, c.lan, c.branch_code,
       c.receipt_date AS as_on_date, p.dpd AS expected, c.dpd_month_start AS actual,
       c.dpd_month_start - p.dpd AS difference, c.dpd_bucket, dpd_bucket_of(p.dpd) AS portfolio_bucket,
       c.collection_amount * (coll_fee_pct(c.dpd_month_start, c.collected_by)
                              - coll_fee_pct(p.dpd, c.collected_by)) / 100 AS amount_at_risk,
       CASE WHEN coll_fee_pct(c.dpd_month_start, c.collected_by) > coll_fee_pct(p.dpd, c.collected_by)
            THEN 'receipt in a higher fee bucket than the portfolio supports'
            WHEN c.dpd_bucket IS DISTINCT FROM dpd_bucket_of(c.dpd_month_start) THEN 'DPD_BUCKET does not match DPD_MONTH_START'
            ELSE 'DPD_MONTH_START differs from the previous month-end DPD' END AS reason,
       CASE WHEN coll_fee_pct(c.dpd_month_start, c.collected_by) > coll_fee_pct(p.dpd, c.collected_by)
            THEN 'High' ELSE 'Low' END AS severity,
       c._row_no AS source_row_no
FROM v_coll c
JOIN v_portfolio p ON p.lan = c.lan AND p.month = last_day(c.receipt_date - INTERVAL 1 MONTH)
WHERE NOT c.is_reversed
  AND (coll_fee_pct(c.dpd_month_start, c.collected_by) > coll_fee_pct(p.dpd, c.collected_by)
       OR c.dpd_bucket IS DISTINCT FROM dpd_bucket_of(c.dpd_month_start)
       OR c.dpd_month_start > p.dpd + 1)
