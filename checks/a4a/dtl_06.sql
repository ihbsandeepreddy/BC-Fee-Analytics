-- DTL-06 Loans disbursed on Sundays and holidays, by branch, for the financial year.
-- requires: portfolio
-- needs: portfolio.disbursement_date
-- population: SELECT count(DISTINCT branch_code) FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
-- param max_share_pct = 5
-- param min_loans = 5
WITH d AS (
  SELECT branch_code, count(*) AS n, sum(disbursement_amount) FILTER (WHERE odd) AS amt, count(*) FILTER (WHERE odd) AS n_odd,
         left(string_agg(lan, ', ' ORDER BY lan) FILTER (WHERE odd), 200) AS examples
  FROM (SELECT *, dayofweek(disbursement_date) = 0 OR list_contains({{holidays}}, disbursement_date) AS odd
        FROM v_disb WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}) GROUP BY ALL)
SELECT branch_code AS entity_id, 'branch' AS entity_type, branch_code, n AS loans, n_odd AS loans_on_shut_days, examples,
       {{max_share_pct}} AS expected, round(100.0 * n_odd / n, 1) AS actual, amt AS amount_at_risk,
       'more than ' || {{max_share_pct}} || '% of the branch''s loans disbursed on Sundays or holidays' AS reason, 'Medium' AS severity
FROM d WHERE n_odd >= {{min_loans}} AND 100.0 * n_odd / n > {{max_share_pct}}
