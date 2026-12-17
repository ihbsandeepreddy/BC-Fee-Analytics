-- FBF-13 Fee booked without events: invoiced fee above our recomputation in the last month of
-- a quarter (A4A RFR-02), and credit notes or negative adjustments posted after the year end
-- for months of the year.
-- requires: fee_ledger
-- population: SELECT count(*) FROM silver_fee_ledger
SELECT CAST(fee_month AS VARCHAR) || '|' || fee_code AS entity_id, 'stream_month' AS entity_type,
       fee_month AS as_on_date, recomputed_fee::VARCHAR AS expected, booked_fee::VARCHAR AS actual,
       difference, difference AS amount_at_risk,
       'invoiced above the recomputed fee in a quarter-end month' AS reason, 'High' AS severity
FROM v_fee_compare
WHERE month(fee_month) IN (3, 6, 9, 12) AND difference > {{threshold}}
  AND fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
UNION ALL
SELECT entry_id, 'ledger_entry', last_day(fee_month), CAST(last_day(fee_month) AS VARCHAR),
       CAST(entry_date AS VARCHAR), fee_amount, abs(fee_amount),
       lower(replace(entry_type, '_', ' ')) || ' posted after the year end for ' || strftime(fee_month, '%b %Y'), 'High'
FROM silver_fee_ledger
WHERE entry_date > {{fy_end}} AND last_day(fee_month) <= last_day({{fy_end}})
  AND (entry_type = 'CREDIT_NOTE' OR (entry_type = 'ADJUSTMENT' AND fee_amount < 0))
