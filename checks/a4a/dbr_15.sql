-- DBR-15 Several loans paid to one customer close together.
-- requires: disbursements
-- needs: disbursements.customer_id, disbursements.disbursement_date
-- population: SELECT count(DISTINCT customer_id) FROM silver_disbursements
-- param window_days = 30
WITH x AS (
  SELECT lan, customer_id, branch_code, product_type, disbursement_date, disbursement_amount,
         days(lag(disbursement_date) OVER w, disbursement_date) AS back, days(disbursement_date, lead(disbursement_date) OVER w) AS ahead
  FROM (SELECT * FROM silver_disbursements WHERE customer_id IS NOT NULL AND disbursement_date IS NOT NULL
        QUALIFY row_number() OVER (PARTITION BY lan ORDER BY _row_no) = 1)
  WINDOW w AS (PARTITION BY customer_id ORDER BY disbursement_date, lan)),
c AS (
  SELECT customer_id, count(*) AS loans, min(least(coalesce(back, 9999), coalesce(ahead, 9999))) AS closest, count(DISTINCT branch_code) AS branches,
         min(branch_code) AS branch_code, string_agg(DISTINCT product_type, ', ' ORDER BY product_type) AS product_type, left(string_agg(lan, ', ' ORDER BY disbursement_date, lan), 400) AS lans,
         min(disbursement_date) AS first_date, max(disbursement_date) AS last_date, sum(disbursement_amount) AS amount
  FROM x WHERE back <= {{window_days}} OR ahead <= {{window_days}} GROUP BY ALL)
SELECT customer_id AS entity_id, 'customer' AS entity_type, customer_id, branch_code, product_type, last_day(last_date) AS as_on_date, lans, first_date, last_date,
       closest AS days_between_closest, branches, 1 AS expected, loans AS actual, amount AS amount_at_risk,
       CASE WHEN closest = 0 THEN 'two loans paid on the same day' ELSE loans || ' loans within ' || {{window_days}} || ' days of each other' END AS reason,
       CASE WHEN closest = 0 OR loans > 2 THEN 'High' ELSE 'Medium' END AS severity
FROM c
