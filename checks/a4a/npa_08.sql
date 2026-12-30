-- NPA-08 Borrower with one NPA loan and one Standard loan: live loans at DPD 0 to 90 of a
-- customer who has another live loan above 90 DPD in the same month. RBI's asset
-- classification directions are borrower-wise, not facility-wise. Our Standard AUM stays loan by
-- loan (DPD 0 to 90), so this test shows the fee effect separately.
-- requires: portfolio
-- needs: portfolio.customer_id, portfolio.dpd
-- population: SELECT count(DISTINCT customer_id) FROM v_portfolio WHERE is_live
WITH n AS (
  SELECT customer_id, month, count(DISTINCT lan) AS npa_loans, min(lan) AS npa_lan, max(dpd) AS npa_dpd, sum(closing_pos) AS npa_pos
  FROM v_portfolio WHERE is_live AND dpd > 90 AND closing_pos > 0 AND customer_id IS NOT NULL GROUP BY ALL)
SELECT p.lan AS entity_id, 'lan' AS entity_type, p.lan, p.customer_id, p.branch_code, p.product_type, p.month AS as_on_date,
       p.closing_pos, p.dpd, n.npa_lan AS customer_npa_loan, n.npa_dpd, n.npa_loans, n.npa_pos,
       'NPA' AS expected, 'STANDARD' AS actual,
       p.closing_pos * base_rate_pct(p.product_type) / 100 / 12 AS amount_at_risk,
       'counted as Standard while the same customer has a loan above 90 DPD' AS reason,
       CASE WHEN p.npa_category ILIKE 'STANDARD' THEN 'High' ELSE 'Medium' END AS severity,
       p._load_id AS source_load_id, p._row_no AS source_row_no
FROM v_portfolio p JOIN n USING (customer_id, month)
WHERE p.is_standard AND p.closing_pos > 0
QUALIFY row_number() OVER (PARTITION BY p.lan ORDER BY p.month DESC, p._row_no) = 1
