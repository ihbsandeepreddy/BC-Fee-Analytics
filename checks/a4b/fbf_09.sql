-- FBF-09 Round-trip cash transactions: a deposit and a withdrawal of the same amount on the
-- same account within 1 day, each earning the servicing fee. Flags agents with 10 or more
-- round trips in a month.
-- requires: cash_transactions
-- population: SELECT count(*) FROM silver_cash_transactions
-- param min_trips = 10
WITH t AS (SELECT * FROM silver_cash_transactions WHERE transaction_status = 'SUCCESS'),
rt AS (
  SELECT d.agent_id, last_day(d.transaction_date) AS month, d.transaction_id, d.transaction_amount
  FROM t d JOIN t w ON w.account_number_masked = d.account_number_masked
   AND w.transaction_type <> d.transaction_type AND w.transaction_amount = d.transaction_amount
   AND abs(date_diff('day', d.transaction_date, w.transaction_date)) <= 1
  WHERE d.transaction_type = 'DEPOSIT')
SELECT agent_id || '|' || CAST(month AS VARCHAR) AS entity_id, 'agent' AS entity_type, agent_id,
       month AS as_on_date, count(DISTINCT transaction_id) AS actual, {{min_trips}} AS expected,
       sum(2 * txn_fee(transaction_amount)) AS amount_at_risk,
       count(DISTINCT transaction_id) || ' round-trip deposits and withdrawals in the month' AS reason,
       'High' AS severity
FROM rt GROUP BY agent_id, month HAVING count(DISTINCT transaction_id) >= {{min_trips}}
