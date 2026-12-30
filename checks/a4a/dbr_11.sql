-- DBR-11 Several new loans to one customer.
-- requires: portfolio
-- months: 2
-- needs: portfolio.customer_id
-- population: SELECT coalesce(sum(loans), 0) FROM v_moves WHERE moved_from <> 'New loan' AND moved_from <> 'Not in the file'
SELECT customer_id || '|' || CAST(month AS VARCHAR) AS entity_id, 'customer' AS entity_type, customer_id, any_value(branch_code) AS branch_code, month AS as_on_date,
       any_value(prev_month) AS compared_with, string_agg(lan, ',' ORDER BY lan) AS lans, 1 AS expected, count(*) AS actual, sum(disbursement_amount) AS amount_at_risk,
       'several new loans to one customer in the month' AS reason, CASE WHEN count(*) > 2 THEN 'High' ELSE 'Medium' END AS severity
FROM v_mom WHERE is_here AND NOT was_here AND is_live AND disbursement_date > prev_month AND customer_id IS NOT NULL
GROUP BY customer_id, month HAVING count(*) > 1
