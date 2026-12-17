-- ATC-10 Government scheme fee (Table VI): new, non-reversed enrolments at APY 75, PMSBY 2 and PMJJBY by season (Jun-Aug 41, Sep-Nov 33, Dec-Feb 22, Mar-May 11), compared with the booked F8 fee by month.
-- requires: fee_ledger, scheme_enrolments
-- population: SELECT count(*) FROM v_fee_compare WHERE fee_code IN ('F8') AND fee_month BETWEEN {{fy_start}} AND {{fy_end}}
SELECT CAST(c.fee_month AS VARCHAR) || '|' || c.fee_code AS entity_id, 'stream_month' AS entity_type,
       c.fee_month AS as_on_date, c.fee_code, c.recomputed_fee AS expected, c.booked_fee AS actual,
       c.difference, abs(c.difference) AS amount_at_risk,
       CASE WHEN c.booked_fee IS NULL THEN 'recomputed fee not booked'
            WHEN c.recomputed_fee IS NULL THEN 'fee booked with nothing in the reports behind it'
            WHEN c.difference > 0 THEN 'booked fee above our recomputation'
            ELSE 'booked fee below our recomputation' END AS reason,
       CASE WHEN c.difference > 0 THEN 'High' ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report,
       (SELECT count(*) FROM silver_scheme_enrolments s WHERE last_day(s.scheme_date) = c.fee_month
          AND (coalesce(s.renewal_flag, FALSE) OR coalesce(s.reversal_flag, FALSE))) AS renewals_or_reversals
FROM v_fee_compare c
WHERE c.fee_code IN ('F8')
  AND c.fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND abs(c.difference) > {{threshold}}
