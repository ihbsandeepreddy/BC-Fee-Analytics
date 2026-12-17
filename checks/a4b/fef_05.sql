-- FEF-05 Unauthorised withdrawals by agents: withdrawals between 11 pm and 5 am, agents
-- serving 10 or more accounts within one hour, withdrawals taking the account to nearly nil
-- soon after opening, and complaints of 'money withdrawn without my knowledge'.
-- requires: cash_transactions
-- population: SELECT count(*) FROM silver_cash_transactions WHERE transaction_type = 'WITHDRAWAL'
-- param accounts_per_hour = 10
WITH w AS (
  SELECT *, try_strptime(transaction_time, '%H:%M:%S') AS ts FROM silver_cash_transactions
  WHERE transaction_type = 'WITHDRAWAL' AND transaction_status = 'SUCCESS'),
night AS (
  SELECT agent_id, count(*) AS n, sum(transaction_amount) AS amt, min(transaction_date) AS d
  FROM w WHERE hour(ts) >= 23 OR hour(ts) < 5 GROUP BY agent_id),
burst AS (
  SELECT agent_id, transaction_date, hour(ts) AS h, count(DISTINCT account_number_masked) AS accts,
         sum(transaction_amount) AS amt
  FROM w WHERE ts IS NOT NULL GROUP BY ALL HAVING count(DISTINCT account_number_masked) >= {{accounts_per_hour}}),
comp AS (
  SELECT c.register_source || '|' || c.complaint_id AS k, c.customer_id, c.employee_id, c.complaint_date
  FROM silver_complaints c
  WHERE regexp_matches(lower(c.complaint_description), 'without my knowledge|withdrawn without|unauthori[sz]ed withdrawal|not withdrawn by me'))
SELECT agent_id AS entity_id, 'agent' AS entity_type, agent_id, d AS as_on_date, n AS actual, amt AS amount_at_risk,
       n || ' withdrawals between 11 pm and 5 am' AS reason, 'High' AS severity
FROM night
UNION ALL
SELECT agent_id || '|' || CAST(transaction_date AS VARCHAR) || ' ' || h || 'h', 'agent', agent_id, transaction_date, accts, amt,
       accts || ' accounts served by one agent within an hour', 'High'
FROM burst
UNION ALL
SELECT k, 'complaint', employee_id, complaint_date, NULL, NULL, 'complaint of a withdrawal without the customer''s knowledge', 'High'
FROM comp
