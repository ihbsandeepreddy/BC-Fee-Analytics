-- ATC-06 Liability servicing fee (Table IV): SUCCESS transactions only, 0.4% of the amount
-- with a minimum of 5 and a maximum of 20. Flags F5 months where the booked fee is above our
-- sourcing plus servicing fee; the details show what failed or reversed transactions would
-- add, so a fee charged on them is visible.
-- requires: cash_transactions, fee_ledger
-- population: SELECT count(*) FROM silver_cash_transactions
WITH s AS (
  SELECT last_day(transaction_date) AS month,
         sum(txn_fee(transaction_amount)) FILTER (WHERE transaction_status = 'SUCCESS') AS servicing,
         sum(txn_fee(transaction_amount)) FILTER (WHERE transaction_status <> 'SUCCESS') AS on_failed,
         count(*) FILTER (WHERE transaction_status <> 'SUCCESS') AS failed_count
  FROM silver_cash_transactions GROUP BY ALL)
SELECT CAST(c.fee_month AS VARCHAR) || '|F5' AS entity_id, 'stream_month' AS entity_type,
       c.fee_month AS as_on_date, c.recomputed_fee AS expected, c.booked_fee AS actual,
       c.difference, abs(c.difference) AS amount_at_risk, s.servicing AS servicing_fee,
       s.on_failed AS fee_on_failed_or_reversed, s.failed_count,
       CASE WHEN s.on_failed > 0 AND abs(c.difference - s.on_failed) <= {{threshold}} / 10
            THEN 'difference equals the fee on failed or reversed transactions'
            ELSE 'booked F5 fee differs from our servicing and sourcing fee' END AS reason,
       CASE WHEN c.difference > 0 THEN 'High' ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report
FROM v_fee_compare c LEFT JOIN s ON s.month = c.fee_month
WHERE c.fee_code = 'F5' AND c.fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND c.difference > {{threshold}}
