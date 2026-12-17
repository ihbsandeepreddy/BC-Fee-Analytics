-- ATC-01 Base fee on Standard AUM: F1 (MFI, BMS) and F3 (BSS) recomputed as average Standard AUM (DPD 0-90, not written off; opening and closing) x 6.75% / 8% x days / 365, plus the Table I performance fee, compared with the booked fee by month. Base and performance parts are in the details.
-- requires: fee_ledger, portfolio
-- population: SELECT count(*) FROM v_fee_compare WHERE fee_code IN ('F1', 'F3') AND fee_month BETWEEN {{fy_start}} AND {{fy_end}}
SELECT CAST(c.fee_month AS VARCHAR) || '|' || c.fee_code AS entity_id, 'stream_month' AS entity_type,
       c.fee_month AS as_on_date, c.fee_code, c.recomputed_fee AS expected, c.booked_fee AS actual,
       c.difference, abs(c.difference) AS amount_at_risk,
       CASE WHEN c.booked_fee IS NULL THEN 'recomputed fee not booked'
            WHEN c.recomputed_fee IS NULL THEN 'fee booked with nothing in the reports behind it'
            WHEN c.difference > 0 THEN 'booked fee above our recomputation'
            ELSE 'booked fee below our recomputation' END AS reason,
       CASE WHEN c.difference > 0 THEN 'High' ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report,
       (SELECT sum(avg_std * base_rate_pct(a.product_type) / 100 * days / 365) FROM v_std_aum a
         WHERE a.month = c.fee_month AND CASE WHEN a.product_type = 'BSS' THEN 'F3' ELSE 'F1' END = c.fee_code
           AND a.product_type IN ('MFI', 'BMS', 'BSS'))::DECIMAL(18,2) AS base_fee,
       (SELECT sum(avg_std) FROM v_std_aum a WHERE a.month = c.fee_month
           AND CASE WHEN a.product_type = 'BSS' THEN 'F3' ELSE 'F1' END = c.fee_code
           AND a.product_type IN ('MFI', 'BMS', 'BSS'))::DECIMAL(18,2) AS avg_standard_aum
FROM v_fee_compare c
WHERE c.fee_code IN ('F1', 'F3')
  AND c.fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND abs(c.difference) > {{threshold}}
