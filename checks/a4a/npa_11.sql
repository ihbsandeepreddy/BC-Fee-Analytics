-- NPA-11 Tranches close to a slab limit: 90+DPD % within band points below a Table I limit, and the
-- monthly performance fee that depends on it. NPA-05 tests why, once the event lists are received.
-- requires: portfolio
-- needs: portfolio.product_type, portfolio.dpd
-- population: SELECT count(*) FROM v_tranche WHERE product_type IN ('MFI', 'BMS', 'BSS')
-- param band = 0.10
-- param min_fee = 500
WITH x AS (
  SELECT *, avg_std * (perf_pct - perf_fee_pct(ceil(dpd90_pct) + 0.0001)) / 100 * days / 365 AS at_stake
  FROM v_tranche
  WHERE product_type IN ('MFI', 'BMS', 'BSS') AND dpd90_pct > 0 AND dpd90_pct < 5 AND ceil(dpd90_pct) - dpd90_pct BETWEEN 0.0001 AND {{band}})
SELECT product_type || '|' || tranche_id || '|' || CAST(month AS VARCHAR) AS entity_id, 'tranche' AS entity_type, month AS as_on_date, product_type,
       branch_code, tranche AS disbursement_month, loans, disbursed, pos_90, ceil(dpd90_pct) AS expected, dpd90_pct AS actual,
       round(disbursed * (ceil(dpd90_pct) - dpd90_pct) / 100, 2) AS more_overdue_needed, at_stake AS amount_at_risk,
       'tranche just inside a better performance slab' AS reason, 'Medium' AS severity
FROM x WHERE at_stake >= {{min_fee}}
