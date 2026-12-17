-- ATC-07 Cash transactions split for fees: same-type transactions on one account in one day,
-- repriced as one transaction. Flags accounts with more than 3 in a day and the top 10
-- agents by extra fee earned from splitting.
-- requires: cash_transactions
-- population: SELECT count(*) FROM silver_cash_transactions WHERE transaction_status = 'SUCCESS'
-- param max_per_day = 3
-- param top_agents = 10
WITH day AS (
  SELECT account_number_masked, transaction_date, transaction_type, any_value(agent_id) AS agent_id,
         count(*) AS n, sum(txn_fee(transaction_amount)) AS actual_fee,
         txn_fee(sum(transaction_amount)) AS repriced_fee
  FROM silver_cash_transactions WHERE transaction_status = 'SUCCESS' GROUP BY ALL),
agent AS (
  SELECT agent_id, sum(actual_fee - repriced_fee) AS extra, count(*) FILTER (WHERE n > 1) AS split_days
  FROM day GROUP BY ALL HAVING sum(actual_fee - repriced_fee) > 0),
ranked AS (SELECT *, row_number() OVER (ORDER BY extra DESC) AS rk FROM agent)
SELECT account_number_masked || '|' || CAST(transaction_date AS VARCHAR) || '|' || transaction_type AS entity_id,
       'account_day' AS entity_type, transaction_date AS as_on_date, agent_id, n AS actual,
       {{max_per_day}} AS expected, actual_fee - repriced_fee AS amount_at_risk,
       n || ' same-type transactions on one account in a day' AS reason, 'High' AS severity
FROM day WHERE n > {{max_per_day}}
UNION ALL
SELECT agent_id, 'agent', NULL, agent_id, split_days, NULL, extra,
       'top ' || {{top_agents}} || ' agent by extra fee from split transactions (rank ' || rk || ')',
       CASE WHEN rk <= 3 THEN 'Medium' ELSE 'Low' END
FROM ranked WHERE rk <= {{top_agents}} AND split_days >= 2
