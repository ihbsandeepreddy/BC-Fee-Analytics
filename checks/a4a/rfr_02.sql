-- RFR-02 Recomputed fee vs books: every stream (F1 to F9) and month, our recomputation from
-- the reports (the tests of section 4) against the booked fee in the ledger and invoices.
-- requires: fee_ledger
-- population: SELECT count(*) FROM v_fee_compare WHERE fee_month BETWEEN {{fy_start}} AND {{fy_end}}
SELECT CAST(fee_month AS VARCHAR) || '|' || fee_code AS entity_id, 'stream_month' AS entity_type,
       fee_month AS as_on_date, fee_code, recomputed_fee AS expected, booked_fee AS actual,
       difference, abs(difference) AS amount_at_risk,
       CASE WHEN booked_fee IS NULL THEN 'recomputed fee not booked'
            WHEN recomputed_fee IS NULL THEN 'booked with nothing in the reports behind it'
            WHEN difference > 0 THEN 'booked above our recomputation'
            ELSE 'booked below our recomputation' END AS reason,
       CASE WHEN difference > 0 THEN 'High' ELSE 'Medium' END AS severity
FROM v_fee_compare
WHERE fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}} + INTERVAL 1 MONTH)
  AND abs(difference) > {{threshold}}
