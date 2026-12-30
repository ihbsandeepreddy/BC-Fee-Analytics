-- FBF-04 DPD aged faster than the calendar: DPD at a month end can rise by at most the days
-- in the month; DPD_MONTH_START on a receipt should equal the previous month-end DPD. Flags
-- larger rises, and receipts whose DPD crossed 180 or 360 just before the receipt.
-- requires: portfolio
-- partial: collections
-- needs: portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio
WITH p AS (
  SELECT lan, month, dpd, branch_code, lag(dpd) OVER (PARTITION BY lan ORDER BY month) AS prev_dpd,
         lag(month) OVER (PARTITION BY lan ORDER BY month) AS prev_month
  FROM v_portfolio),
rise AS (
  SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, month AS as_on_date,
         prev_dpd + date_diff('day', prev_month, month) AS expected, dpd AS actual,
         dpd - prev_dpd - date_diff('day', prev_month, month) AS difference, NULL::DECIMAL(18,2) AS amount_at_risk,
         'DPD rose by more than the days in the month' AS reason, 'Medium' AS severity
  FROM p WHERE prev_dpd IS NOT NULL AND dpd - prev_dpd > date_diff('day', prev_month, month)),
rec AS (
  SELECT c.receipt_id, 'receipt', c.lan, c.branch_code, c.receipt_date, p.dpd, c.dpd_month_start,
         c.dpd_month_start - p.dpd,
         c.collection_amount * (coll_fee_pct(c.dpd_month_start, c.collected_by) - coll_fee_pct(p.dpd, c.collected_by)) / 100,
         'DPD_MONTH_START aged past a fee threshold (' || p.dpd || ' -> ' || c.dpd_month_start || ')', 'High'
  FROM v_coll c JOIN v_portfolio p ON p.lan = c.lan AND p.month = last_day(c.receipt_date - INTERVAL 1 MONTH)
  WHERE NOT c.is_reversed AND c.dpd_month_start > p.dpd + 1
    AND coll_fee_pct(c.dpd_month_start, c.collected_by) > coll_fee_pct(p.dpd, c.collected_by))
SELECT * FROM rise UNION ALL SELECT * FROM rec
