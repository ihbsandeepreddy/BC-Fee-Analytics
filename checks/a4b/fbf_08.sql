-- FBF-08 Accounts opened for the fee: savings and current accounts with no transaction in
-- their first 90 days or closed within 90 days, and agents opening more than 20 accounts in a
-- day.
-- requires: accounts_opened, cash_transactions
-- population: SELECT count(*) FROM silver_accounts_opened
-- param days = 90
-- param max_per_day = 20
WITH a AS (
  SELECT a.*, (SELECT count(*) FROM silver_cash_transactions t
               WHERE t.account_number_masked = a.account_number_masked
                 AND t.transaction_date BETWEEN a.account_opening_date
                     AND a.account_opening_date + INTERVAL ({{days}}) DAY) AS txns
  FROM silver_accounts_opened a),
acc AS (
  SELECT account_number_masked AS entity_id, 'account' AS entity_type, customer_id, agent_id, branch_code,
         account_opening_date AS as_on_date, txns AS actual, account_fee(account_type, opening_amount) AS amount_at_risk,
         CASE WHEN date_diff('day', account_opening_date, account_closure_date) <= {{days}}
              THEN 'closed ' || date_diff('day', account_opening_date, account_closure_date) || ' days after opening'
              ELSE 'no transaction in the first ' || {{days}} || ' days' END AS reason,
         CASE WHEN date_diff('day', account_opening_date, account_closure_date) <= {{days}} AND txns = 0 THEN 'High' ELSE 'Medium' END AS severity
  FROM a
  WHERE account_type IN ('SA', 'CA')
    AND (date_diff('day', account_opening_date, account_closure_date) <= {{days}}
         OR (txns = 0 AND account_opening_date + INTERVAL ({{days}}) DAY <= {{fy_end}}))),
ag AS (
  SELECT agent_id || '|' || CAST(account_opening_date AS VARCHAR), 'agent', NULL, agent_id, any_value(branch_code),
         account_opening_date, count(*), sum(account_fee(account_type, opening_amount)),
         count(*) || ' accounts opened by one agent in a day', 'High'
  FROM silver_accounts_opened GROUP BY agent_id, account_opening_date HAVING count(*) > {{max_per_day}})
SELECT * FROM acc UNION ALL SELECT * FROM ag
