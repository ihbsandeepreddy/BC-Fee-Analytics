-- ATC-03 90+DPD collection fee (Table II): receipts with DPD at the start of the month above 90, net of reversals, at 25% / 30% / 35% (10% where COLLECTED_BY = BANK_AGENCY), compared with the booked F2 fee by month.
-- requires: fee_ledger, collections
-- population: SELECT count(*) FROM v_fee_compare WHERE fee_code IN ('F2') AND fee_month BETWEEN {{fy_start}} AND {{fy_end}}
SELECT CAST(c.fee_month AS VARCHAR) || '|' || c.fee_code AS entity_id, 'stream_month' AS entity_type,
       c.fee_month AS as_on_date, c.fee_code, c.recomputed_fee AS expected, c.booked_fee AS actual,
       c.difference, abs(c.difference) AS amount_at_risk,
       CASE WHEN c.booked_fee IS NULL THEN 'recomputed fee not booked'
            WHEN c.recomputed_fee IS NULL THEN 'fee booked with nothing in the reports behind it'
            WHEN c.difference > 0 THEN 'booked fee above our recomputation'
            ELSE 'booked fee below our recomputation' END AS reason,
       CASE WHEN c.difference > 0 THEN 'High' ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report,
       (SELECT sum(collection_amount) FROM v_coll WHERE month = c.fee_month AND NOT is_reversed
          AND dpd_month_start > 90) AS collections_90_plus,
       (SELECT sum(collection_amount) FROM v_coll WHERE month = c.fee_month AND NOT is_reversed
          AND dpd_month_start > 90 AND collected_by = 'BANK_AGENCY') AS of_which_bank_agency
FROM v_fee_compare c
WHERE c.fee_code IN ('F2')
  AND c.fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND abs(c.difference) > {{threshold}}
