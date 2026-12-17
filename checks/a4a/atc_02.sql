-- ATC-02 Tranche performance fee (Table I). For each month, the performance fee implied by
-- the books (booked F1 / F3 less our base fee) is compared with our tranche-by-tranche
-- performance fee. The tranches behind our figure (slab and 90+DPD %) are in v_tranche and
-- on the Fee recomputation page.
-- requires: fee_ledger, portfolio
-- population: SELECT count(*) FROM v_tranche WHERE month BETWEEN {{fy_start}} AND {{fy_end}}
WITH base AS (
  SELECT month, CASE WHEN product_type = 'BSS' THEN 'F3' ELSE 'F1' END AS fee_code,
         sum(avg_std * base_rate_pct(product_type) / 100 * days / 365) AS base_fee
  FROM v_std_aum WHERE product_type IN ('MFI', 'BMS', 'BSS') GROUP BY ALL),
perf AS (
  SELECT month, CASE WHEN product_type = 'BSS' THEN 'F3' ELSE 'F1' END AS fee_code,
         sum(avg_std * perf_pct / 100 * days / 365) AS perf_fee,
         count(*) AS tranches, count(*) FILTER (WHERE perf_pct = 0) AS tranches_nil
  FROM v_tranche WHERE product_type IN ('MFI', 'BMS', 'BSS') GROUP BY ALL)
SELECT CAST(b.month AS VARCHAR) || '|' || b.fee_code || ' performance' AS entity_id,
       'stream_month' AS entity_type, b.month AS as_on_date,
       round(p.perf_fee, 2) AS expected, round(k.booked_fee - b.base_fee, 2) AS actual,
       round(k.booked_fee - b.base_fee - coalesce(p.perf_fee, 0), 2) AS difference,
       abs(round(k.booked_fee - b.base_fee - coalesce(p.perf_fee, 0), 2)) AS amount_at_risk,
       p.tranches, p.tranches_nil,
       'performance fee implied by the books differs from our tranche slabs' AS reason,
       CASE WHEN k.booked_fee - b.base_fee > coalesce(p.perf_fee, 0) THEN 'High' ELSE 'Medium' END AS severity,
       'fee_ledger' AS source_report
FROM base b JOIN v_fee_booked k ON k.fee_month = b.month AND k.fee_code = b.fee_code
LEFT JOIN perf p ON p.month = b.month AND p.fee_code = b.fee_code
WHERE b.month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND abs(k.booked_fee - b.base_fee - coalesce(p.perf_fee, 0)) > {{threshold}}
