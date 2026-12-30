-- ATC-13 Written-off, sold and closed loans in the Portfolio file: one line per month, status
-- and product, with the base fee a DPD-only computation would have charged on them. They are
-- already left out of our Standard AUM.
-- requires: portfolio
-- needs: portfolio.book_status
-- population: SELECT count(*) FROM v_portfolio WHERE NOT is_live
SELECT CAST(month AS VARCHAR) || '|' || coalesce(book_status, 'WRITTEN_OFF') || '|' || coalesce(product_type, 'NOT MAPPED') AS entity_id,
       'segment' AS entity_type, month AS as_on_date, product_type, coalesce(book_status, 'WRITTEN_OFF') AS book_status,
       count(*) AS loans_in_file, sum(closing_pos) AS pos_in_file,
       0 AS expected, count(*) FILTER (WHERE dpd <= 90 AND closing_pos > 0) AS actual,
       sum(closing_pos) FILTER (WHERE dpd <= 90) AS pos_at_dpd_0_90,
       sum(closing_pos * base_rate_pct(product_type) / 100 / 12) FILTER (WHERE dpd <= 90) AS amount_at_risk,
       'loans not on the live book shown at DPD 0 to 90 with principal outstanding' AS reason, 'High' AS severity
FROM v_portfolio WHERE NOT is_live
GROUP BY month, book_status, product_type
HAVING count(*) FILTER (WHERE dpd <= 90 AND closing_pos > 0) > 0
