-- FSB-09 Deposit window dressing: deposits in the last 5 days of a quarter withdrawn from the
-- same account in the first 10 days of the next quarter (80% or more), and accounts opened in
-- the last 5 days of a quarter and closed soon after.
-- requires: cash_transactions
-- population: SELECT count(*) FROM silver_cash_transactions WHERE transaction_type = 'DEPOSIT'
-- param last_days = 5
-- param first_days = 10
-- param withdrawn_pct = 80
-- param min_deposit = 10000
WITH t AS (SELECT * FROM silver_cash_transactions WHERE transaction_status = 'SUCCESS'),
dep AS (
  SELECT account_number_masked, any_value(agent_id) AS agent_id, date_trunc('quarter', transaction_date)::DATE AS q,
         sum(transaction_amount) AS amt, max(transaction_date) AS d
  FROM t WHERE transaction_type = 'DEPOSIT' AND month(transaction_date) IN (3, 6, 9, 12)
    AND day(transaction_date) > day(last_day(transaction_date)) - {{last_days}}
  GROUP BY ALL),
wd AS (
  SELECT d.account_number_masked, d.agent_id, d.q, d.amt, d.d,
         (SELECT sum(w.transaction_amount) FROM t w WHERE w.account_number_masked = d.account_number_masked
            AND w.transaction_type = 'WITHDRAWAL'
            AND w.transaction_date BETWEEN (d.q + INTERVAL 3 MONTH)::DATE
                AND (d.q + INTERVAL 3 MONTH)::DATE + INTERVAL ({{first_days}} - 1) DAY) AS out_amt
  FROM dep d)
SELECT account_number_masked AS entity_id, 'account' AS entity_type, agent_id, d AS as_on_date,
       amt AS expected, out_amt AS actual, amt AS amount_at_risk,
       round(100.0 * out_amt / amt) || '% of a quarter-end deposit withdrawn in the next ' || {{first_days}} || ' days' AS reason,
       'Medium' AS severity
FROM wd WHERE amt >= {{min_deposit}} AND out_amt >= amt * {{withdrawn_pct}} / 100
UNION ALL
SELECT account_number_masked, 'account', agent_id, account_opening_date, NULL, NULL, opening_amount,
       'opened in the last days of a quarter and closed within 30 days', 'Medium'
FROM silver_accounts_opened
WHERE month(account_opening_date) IN (3, 6, 9, 12)
  AND day(account_opening_date) > day(last_day(account_opening_date)) - {{last_days}}
  AND date_diff('day', account_opening_date, account_closure_date) <= 30
