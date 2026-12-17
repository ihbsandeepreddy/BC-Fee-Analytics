-- DCI-02 Duplicates: repeated Key values in each report, and near-duplicate receipts and
-- cash transactions (same loan or account, amount and date under a different ID).
-- requires: portfolio
-- population: SELECT (SELECT count(*) FROM silver_portfolio) + (SELECT count(*) FROM silver_collections)
WITH k AS (
  SELECT 'portfolio' AS report, lan || '|' || CAST(month AS VARCHAR) AS k, lan, count(*) AS n,
         NULL::DECIMAL(18,2) AS amt
  FROM v_portfolio GROUP BY ALL HAVING count(*) > 1
  UNION ALL SELECT 'collections', receipt_id, any_value(lan), count(*),
         sum(collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100)
  FROM silver_collections GROUP BY receipt_id HAVING count(*) > 1
  UNION ALL SELECT 'accounts_opened', account_number_masked, NULL, count(*),
         sum(account_fee(account_type, opening_amount))
  FROM silver_accounts_opened GROUP BY account_number_masked HAVING count(*) > 1
  UNION ALL SELECT 'cash_transactions', transaction_id, NULL, count(*), sum(txn_fee(transaction_amount))
  FROM silver_cash_transactions GROUP BY transaction_id HAVING count(*) > 1
  UNION ALL SELECT 'insurance', policy_number, any_value(lan), count(*), sum(insurance_fee(insurance_type))
  FROM silver_insurance GROUP BY policy_number HAVING count(*) > 1
  UNION ALL SELECT 'scheme_enrolments', enrolment_id, NULL, count(*), NULL
  FROM silver_scheme_enrolments GROUP BY enrolment_id HAVING count(*) > 1
  UNION ALL SELECT 'complaints', register_source || '|' || complaint_id, any_value(lan), count(*), NULL
  FROM silver_complaints GROUP BY ALL HAVING count(*) > 1),
near AS (
  SELECT 'collections (near duplicate)' AS report,
         string_agg(DISTINCT receipt_id, ',' ORDER BY receipt_id) AS k, lan,
         count(DISTINCT receipt_id) AS n,
         max(collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100) AS amt
  FROM v_coll WHERE NOT is_reversed
  GROUP BY lan, receipt_date, collection_amount HAVING count(DISTINCT receipt_id) > 1
  UNION ALL
  SELECT 'cash_transactions (near duplicate)', string_agg(DISTINCT transaction_id, ',' ORDER BY transaction_id),
         NULL, count(DISTINCT transaction_id), max(txn_fee(transaction_amount))
  FROM silver_cash_transactions
  WHERE transaction_status = 'SUCCESS' AND transaction_time IS NOT NULL
  GROUP BY account_number_masked, transaction_date, transaction_time, transaction_type,
           transaction_amount
  HAVING count(DISTINCT transaction_id) > 1)
SELECT report || '|' || k AS entity_id, 'record' AS entity_type, lan, n AS actual, 1 AS expected,
       amt AS amount_at_risk,
       CASE WHEN report LIKE '%near%' THEN 'near duplicate: same loan/account, amount and date'
            ELSE 'duplicate key' END AS reason,
       CASE WHEN amt > 0 THEN 'High' ELSE 'Medium' END AS severity,
       split_part(report, ' ', 1) AS source_report
FROM (SELECT * FROM k UNION ALL SELECT * FROM near)
