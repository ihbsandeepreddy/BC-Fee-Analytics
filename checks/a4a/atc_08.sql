-- ATC-08 Insurance referral fee (Table V): CREDIT_SHIELD and HOSPICASH earn 75 each; policies
-- cancelled in the free-look period earn nothing. Flags F6 months where the booked fee differs
-- and policies with no linked loan.
-- requires: insurance, fee_ledger
-- population: SELECT count(*) FROM silver_insurance
WITH m AS (
  SELECT CAST(fee_month AS VARCHAR) || '|F6' AS entity_id, 'stream_month' AS entity_type,
         fee_month AS as_on_date, NULL AS lan, recomputed_fee::VARCHAR AS expected,
         booked_fee::VARCHAR AS actual, difference, abs(difference) AS amount_at_risk,
         'booked F6 fee differs from eligible policies x 75' AS reason,
         CASE WHEN difference > 0 THEN 'High' ELSE 'Medium' END AS severity
  FROM v_fee_compare
  WHERE fee_code = 'F6' AND fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
    AND abs(difference) > {{threshold}}),
p AS (
  SELECT i.policy_number, 'policy', last_day(i.insurance_date), i.lan, 'linked loan',
         coalesce(i.lan, '(blank)'), NULL::DECIMAL(18,2), insurance_fee(i.insurance_type),
         'policy with no linked loan in the disbursement register or portfolio', 'Medium'
  FROM silver_insurance i
  WHERE i.lan IS NULL OR i.lan NOT IN (SELECT lan FROM v_disb WHERE lan IS NOT NULL))
SELECT * FROM m UNION ALL SELECT * FROM p
