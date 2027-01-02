-- FBF-02 Staff-funded instalments: cash receipts on loans at 30 to 90 DPD, of about one
-- instalment, many in one branch on one day. Flags a branch-day with 10 or more such
-- receipts where most of the loans are overdue again at the next month end.
-- requires: collections, portfolio
-- population: SELECT count(*) FROM silver_collections WHERE dpd_month_start BETWEEN 30 AND 90
-- param min_receipts = 10
WITH r AS (
  SELECT c.receipt_id, c.lan, c.branch_code, c.receipt_date, c.collection_amount,
         d.disbursement_amount / 24 AS approx_emi, p.dpd AS next_dpd
  FROM v_coll c JOIN v_disb d USING (lan)
  LEFT JOIN v_portfolio p ON p.lan = c.lan AND p.month = c.month
  WHERE NOT c.is_reversed AND c.collection_mode = 'CASH' AND c.dpd_month_start BETWEEN 30 AND 90
    AND c.collection_amount <= d.disbursement_amount / 24 * 1.6),
g AS (
  SELECT branch_code, receipt_date, count(*) AS n, count(*) FILTER (WHERE next_dpd > 30) AS overdue_again,
         sum(collection_amount) AS amt, string_agg(lan, ',' ORDER BY lan) AS lans
  FROM r GROUP BY ALL)
SELECT branch_code || '|' || CAST(receipt_date AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code,
       receipt_date AS as_on_date, n AS actual, overdue_again, lans, amt AS amount_at_risk,
       n || ' one-instalment cash receipts on overdue loans in one day; ' || overdue_again || ' overdue again' AS reason,
       'High' AS severity
FROM g WHERE n >= {{min_receipts}} AND overdue_again > n / 2
