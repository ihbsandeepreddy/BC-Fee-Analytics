-- DTL-02 Activity at odd times: receipts and cash transactions on Sundays or bank holidays
-- ({{holidays}} in the settings), and cash transactions between 11 pm and 5 am. Flags a
-- branch (receipts) or agent (cash transactions) with more than 2% of its activity at odd
-- times.
-- requires: collections
-- population: SELECT count(*) FROM silver_collections
-- param max_share_pct = 2
-- param min_items = 20
WITH r AS (
  SELECT branch_code AS who, 'branch' AS kind, count(*) AS n,
         count(*) FILTER (WHERE dayofweek(receipt_date) = 0
                           OR list_contains({{holidays}}, receipt_date)) AS odd
  FROM silver_collections GROUP BY ALL),
t AS (
  SELECT agent_id AS who, 'agent' AS kind, count(*) AS n,
         count(*) FILTER (WHERE dayofweek(transaction_date) = 0
                           OR list_contains({{holidays}}, transaction_date)
                           OR hour(try_strptime(transaction_time, '%H:%M:%S')) >= 23
                           OR hour(try_strptime(transaction_time, '%H:%M:%S')) < 5) AS odd
  FROM silver_cash_transactions GROUP BY ALL)
SELECT who AS entity_id, kind AS entity_type, n AS population, odd AS actual,
       round(100.0 * odd / n, 2) AS difference,
       CASE kind WHEN 'branch' THEN who END AS branch_code,
       CASE kind WHEN 'agent' THEN who END AS agent_id,
       'share of activity on Sundays, holidays or at night above ' || {{max_share_pct}} || '%' AS reason,
       CASE WHEN 100.0 * odd / n > 3 * {{max_share_pct}} THEN 'High' ELSE 'Medium' END AS severity,
       CASE kind WHEN 'branch' THEN 'collections' ELSE 'cash_transactions' END AS source_report
FROM (SELECT * FROM r UNION ALL SELECT * FROM t)
WHERE who IS NOT NULL AND n >= {{min_items}} AND 100.0 * odd / n > {{max_share_pct}}
