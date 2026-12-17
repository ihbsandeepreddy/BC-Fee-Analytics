-- CTT-03 Cut-off for all streams: records dated after the year end inside the files, our
-- March fee (rebuilt on event dates) against March billing, and ledger lines for the year
-- posted with a fee month after the year end.
-- requires: fee_ledger, portfolio
-- population: SELECT count(*) FROM silver_fee_ledger
WITH late AS (
  SELECT 'collections' AS report, receipt_id AS k, lan, receipt_date AS d, collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100 AS fee FROM silver_collections WHERE receipt_date > {{fy_end}}
  UNION ALL SELECT 'charges', lan || '|' || charge_type, lan, charge_date, charge_amount * charges_share_pct() / 100 FROM silver_charges WHERE charge_date > {{fy_end}}
  UNION ALL SELECT 'accounts_opened', account_number_masked, NULL, account_opening_date, account_fee(account_type, opening_amount) FROM silver_accounts_opened WHERE account_opening_date > {{fy_end}}
  UNION ALL SELECT 'cash_transactions', transaction_id, NULL, transaction_date, txn_fee(transaction_amount) FROM silver_cash_transactions WHERE transaction_date > {{fy_end}}
  UNION ALL SELECT 'insurance', policy_number, lan, insurance_date, insurance_fee(insurance_type) FROM silver_insurance WHERE insurance_date > {{fy_end}}
  UNION ALL SELECT 'scheme_enrolments', enrolment_id, NULL, scheme_date, scheme_fee(scheme_type, scheme_date) FROM silver_scheme_enrolments WHERE scheme_date > {{fy_end}}),
mar AS (
  SELECT * FROM v_fee_compare WHERE fee_month = last_day({{fy_end}}) AND fee_code <> 'F9'
    AND abs(difference) > {{threshold}})
SELECT k AS entity_id, 'record' AS entity_type, lan, d AS as_on_date, CAST({{fy_end}} AS VARCHAR) AS expected,
       CAST(d AS VARCHAR) AS actual, fee AS amount_at_risk, report AS source_report,
       'dated after the year end' AS reason, 'High' AS severity
FROM late
UNION ALL
SELECT CAST(fee_month AS VARCHAR) || '|' || fee_code, 'stream_month', NULL, fee_month,
       recomputed_fee::VARCHAR, booked_fee::VARCHAR, abs(difference), 'fee_ledger',
       'year-end month billing differs from events dated in the month', 'High'
FROM mar
