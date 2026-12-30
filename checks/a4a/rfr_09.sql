-- RFR-09 Sales just before a better slab.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd
-- population: SELECT count(*) FROM v_tranche
WITH o AS (
  SELECT month, product_type, branch_code, tranche, sum(pos_before) AS left_pos, sum(loans) AS left_loans
  FROM v_moves WHERE moved_from = 'DPD above 90' AND moved_to IN ('Sold', 'Closed', 'Not in the file') GROUP BY ALL)
SELECT t.product_type || '|' || t.tranche_id || '|' || CAST(t.month AS VARCHAR) AS entity_id, 'tranche' AS entity_type, t.month AS as_on_date,
       t.product_type, t.branch_code, t.tranche AS disbursement_month, o.left_loans, o.left_pos, p.dpd90_pct AS expected, t.dpd90_pct AS actual,
       t.avg_std * (t.perf_pct - p.perf_pct) / 100 * t.days / 365 AS amount_at_risk,
       'better slab in the month its overdue loans were sold, closed or left the file' AS reason, 'High' AS severity
FROM v_tranche t JOIN v_months m ON m.month = t.month
JOIN v_tranche p ON p.month = m.prev_month AND p.product_type = t.product_type AND p.branch_code = t.branch_code AND p.tranche = t.tranche
JOIN o ON o.month = t.month AND o.product_type = t.product_type AND o.branch_code = t.branch_code AND o.tranche = t.tranche
WHERE t.perf_pct > p.perf_pct
