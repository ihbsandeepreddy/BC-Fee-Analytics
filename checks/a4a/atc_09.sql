-- ATC-09 Other loan products (F7): the 8% to 10% rate is only for products launched on or
-- after 1 January 2026. Flags OTHER loans disbursed before that date (an older product
-- billed at the new rate) and F7 months where the booked fee is outside 8% to 10% of the
-- average AUM.
-- requires: portfolio
-- partial: fee_ledger
-- needs: portfolio.product_type
-- population: SELECT count(DISTINCT lan) FROM v_portfolio WHERE product_type = 'OTHER'
-- param launch_from = 2026-01-01
-- param rate_min_pct = 8
-- param rate_max_pct = 10
WITH old AS (
  SELECT l.lan AS entity_id, 'lan' AS entity_type, l.month AS as_on_date, l.lan, l.branch_code,
         CAST({{launch_from}} AS VARCHAR) AS expected, CAST(d.disbursement_date AS VARCHAR) AS actual,
         NULL::DECIMAL(18,2) AS difference,
         l.closing_pos * base_rate_pct('OTHER') / 100 / 12 AS amount_at_risk,
         'OTHER product disbursed before the launch date of new products' AS reason,
         'High' AS severity
  FROM v_loan l JOIN v_disb d USING (lan)
  WHERE l.product_type = 'OTHER' AND d.disbursement_date < {{launch_from}}),
rate AS (
  SELECT CAST(a.month AS VARCHAR) || '|F7', 'stream_month', a.month, NULL, NULL,
         {{rate_min_pct}} || '% to ' || {{rate_max_pct}} || '%',
         round(100.0 * b.booked_fee * 365 / nullif(a.avg_std * a.days, 0), 2) || '%',
         NULL::DECIMAL(18,2), b.booked_fee,
         'F7 booked at a rate outside 8% to 10% of average AUM', 'High'
  FROM v_std_aum a JOIN v_fee_booked b ON b.fee_month = a.month AND b.fee_code = 'F7'
  WHERE a.product_type = 'OTHER' AND a.month BETWEEN {{fy_start}} AND last_day({{fy_end}})
    AND (100.0 * b.booked_fee * 365 / nullif(a.avg_std * a.days, 0) > {{rate_max_pct}} + 0.05
      OR 100.0 * b.booked_fee * 365 / nullif(a.avg_std * a.days, 0) < {{rate_min_pct}} - 0.05))
SELECT * FROM old UNION ALL SELECT * FROM rate
