-- ATC-05 Liability sourcing fee (Table III): new accounts only (RENEWAL_FLAG = N) priced
-- CA 100, SA 25, RD 10, FD 0.5% capped at 100. Flags F5 months where the booked fee is
-- above our sourcing plus servicing fee, renewals, and accounts closed within 30 days.
-- requires: accounts_opened, fee_ledger
-- population: SELECT count(*) FROM silver_accounts_opened
-- param closed_within_days = 30
WITH m AS (
  SELECT CAST(fee_month AS VARCHAR) || '|F5' AS entity_id, 'stream_month' AS entity_type,
         fee_month AS as_on_date, NULL AS agent_id, recomputed_fee::VARCHAR AS expected,
         booked_fee::VARCHAR AS actual, difference, abs(difference) AS amount_at_risk,
         'booked F5 fee differs from accounts and transactions priced on the grid' AS reason,
         CASE WHEN difference > 0 THEN 'High' ELSE 'Medium' END AS severity
  FROM v_fee_compare
  WHERE fee_code = 'F5' AND fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
    AND abs(difference) > {{threshold}}),
a AS (
  SELECT account_number_masked, 'account', last_day(account_opening_date), agent_id,
         'new account'::VARCHAR,
         CASE WHEN renewal_flag THEN 'renewal' ELSE 'closed after '
              || date_diff('day', account_opening_date, account_closure_date) || ' days' END,
         NULL::DECIMAL(18,2), account_fee(account_type, opening_amount),
         CASE WHEN renewal_flag THEN 'renewal: earns no sourcing fee'
              ELSE 'closed within ' || {{closed_within_days}} || ' days of opening' END,
         CASE WHEN renewal_flag THEN 'Low' ELSE 'Medium' END
  FROM silver_accounts_opened
  WHERE renewal_flag
     OR date_diff('day', account_opening_date, account_closure_date) BETWEEN 0 AND {{closed_within_days}})
SELECT * FROM m UNION ALL SELECT * FROM a
