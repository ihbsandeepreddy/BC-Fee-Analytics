-- CTT-12 Tranches moved to a better slab without collections.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd, portfolio.principal_paid
-- population: SELECT count(*) FROM v_tranche
-- param min_share_pct = 50
-- param min_fee = 500
WITH o AS (
  SELECT month, product_type, branch_code, tranche, sum(pos_before) FILTER (WHERE moved_from = 'DPD above 90') AS before,
         coalesce(sum(pos_after) FILTER (WHERE moved_to = 'DPD above 90'), 0) AS after,
         coalesce(sum(principal_moved) FILTER (WHERE moved_from = 'DPD above 90'), 0) AS paid,
         coalesce(sum(loans) FILTER (WHERE moved_from = 'DPD above 90' AND moved_to IN ('Sold', 'Closed', 'Not in the file')), 0) AS gone
  FROM v_moves GROUP BY ALL),
x AS (
  SELECT t.*, p.dpd90_pct AS pct_before, o.before, o.after, o.paid, t.avg_std * (t.perf_pct - p.perf_pct) / 100 * t.days / 365 AS fee
  FROM v_tranche t JOIN v_months m ON m.month = t.month
  JOIN v_tranche p ON p.month = m.prev_month AND p.product_type = t.product_type AND p.branch_code = t.branch_code AND p.tranche = t.tranche
  JOIN o ON o.month = t.month AND o.product_type = t.product_type AND o.branch_code = t.branch_code AND o.tranche = t.tranche
  WHERE t.perf_pct > p.perf_pct AND o.gone = 0)
SELECT product_type || '|' || tranche_id || '|' || CAST(month AS VARCHAR) AS entity_id, 'tranche' AS entity_type, month AS as_on_date, product_type, branch_code,
       tranche AS disbursement_month, before AS npa_last_month, after AS npa_now, paid AS principal_paid, pct_before AS expected, dpd90_pct AS actual,
       fee AS amount_at_risk, 'better slab, but little was collected on the overdue loans' AS reason, 'High' AS severity
FROM x WHERE before - after > 0 AND paid < (before - after) * {{min_share_pct}} / 100 AND fee >= {{min_fee}}
