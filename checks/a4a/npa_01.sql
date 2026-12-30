-- NPA-01 Standard vs NPA tagging: our tag is Standard at DPD 0-90 and NPA above 90. Flags
-- loans above 90 DPD tagged STANDARD (they stay in the fee base) and the reverse.
-- requires: portfolio
-- needs: portfolio.asset_class, portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio
SELECT lan AS entity_id, 'lan' AS entity_type, lan, branch_code, product_type,
       max(month) AS as_on_date, 'NPA' AS expected, 'STANDARD' AS actual, max(dpd) AS max_dpd,
       count(*) AS months_mis_tagged,
       sum(closing_pos * base_rate_pct(product_type) / 100 / 12) FILTER (WHERE NOT coalesce(write_off_flag, FALSE)) AS amount_at_risk,
       'loan above 90 DPD tagged STANDARD' AS reason, 'High' AS severity
FROM v_portfolio WHERE dpd > 90 AND asset_class = 'STANDARD'
GROUP BY lan, branch_code, product_type
UNION ALL
SELECT lan, 'lan', lan, branch_code, product_type, max(month), 'STANDARD', 'NPA', max(dpd), count(*),
       NULL, 'loan at 0-90 DPD tagged NPA', 'Low'
FROM v_portfolio WHERE dpd BETWEEN 0 AND 90 AND asset_class = 'NPA'
  AND NOT coalesce(write_off_flag, FALSE)
GROUP BY lan, branch_code, product_type
