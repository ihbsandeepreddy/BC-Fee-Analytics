-- DCI-06 Same label written in different ways (NORMAL / NORmal). One line per label.
-- requires: portfolio
-- population: SELECT 9
WITH u AS (
  SELECT 'loan_status' AS col, loan_status AS v, count(*) AS n FROM v_portfolio WHERE loan_status IS NOT NULL GROUP BY loan_status
  UNION ALL
  SELECT 'stage' AS col, stage AS v, count(*) AS n FROM v_portfolio WHERE stage IS NOT NULL GROUP BY stage
  UNION ALL
  SELECT 'dpd_bucketing' AS col, dpd_bucketing AS v, count(*) AS n FROM v_portfolio WHERE dpd_bucketing IS NOT NULL GROUP BY dpd_bucketing
  UNION ALL
  SELECT 'npa_category' AS col, npa_category AS v, count(*) AS n FROM v_portfolio WHERE npa_category IS NOT NULL GROUP BY npa_category
  UNION ALL
  SELECT 'emi_frequency' AS col, emi_frequency AS v, count(*) AS n FROM v_portfolio WHERE emi_frequency IS NOT NULL GROUP BY emi_frequency
  UNION ALL
  SELECT 'rural_urban' AS col, rural_urban AS v, count(*) AS n FROM v_portfolio WHERE rural_urban IS NOT NULL GROUP BY rural_urban
  UNION ALL
  SELECT 'product_category_new' AS col, product_category_new AS v, count(*) AS n FROM v_portfolio WHERE product_category_new IS NOT NULL GROUP BY product_category_new
  UNION ALL
  SELECT 'business_vertical' AS col, business_vertical AS v, count(*) AS n FROM v_portfolio WHERE business_vertical IS NOT NULL GROUP BY business_vertical
  UNION ALL
  SELECT 'state' AS col, state AS v, count(*) AS n FROM v_portfolio WHERE state IS NOT NULL GROUP BY state)
SELECT 'portfolio.' || col || '|' || upper(regexp_replace(v, '[\s_.-]', '', 'g')) AS entity_id, 'column' AS entity_type,
       1 AS expected, count(*) AS actual, string_agg(v || ' (' || n || ')', ', ' ORDER BY n DESC) AS spellings,
       'label written in more than one way' AS reason, 'Low' AS severity
FROM u GROUP BY col, upper(regexp_replace(v, '[\s_.-]', '', 'g')) HAVING count(*) > 1
