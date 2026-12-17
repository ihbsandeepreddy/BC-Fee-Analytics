-- FBF-10 Insurance and scheme enrolments forced or redated: policies on customers with no
-- active loan (or issued after the loan closed), branches where more than 5% of policies or
-- enrolments are cancelled or reversed within 30 days, and PMJJBY enrolments spiking on the
-- first days of a higher-rate season (1 June).
-- requires: insurance, portfolio
-- population: SELECT count(*) FROM silver_insurance
-- param early_days = 30
-- param early_pct = 5
-- param min_items = 10
-- param spike_ratio = 3
-- param min_spike = 10
WITH last_pf AS (SELECT lan, max(month) AS last_month, min(month) AS first_month FROM v_portfolio GROUP BY lan),
pol AS (
  SELECT i.policy_number AS entity_id, 'policy' AS entity_type, i.lan, i.customer_id, NULL AS branch_code,
         i.insurance_date AS as_on_date, insurance_fee(i.insurance_type) AS amount_at_risk,
         CASE WHEN l.lan IS NULL THEN 'policy on a customer with no loan in the portfolio'
              ELSE 'policy issued after the loan left the portfolio' END AS reason, 'High' AS severity
  FROM silver_insurance i LEFT JOIN last_pf l ON l.lan = i.lan
  WHERE i.lan IS NOT NULL AND (l.lan IS NULL OR i.insurance_date > l.last_month + INTERVAL 1 MONTH)),
br AS (
  SELECT coalesce(d.branch_code, '(unknown)') AS branch_code, count(*) AS n,
         count(*) FILTER (WHERE date_diff('day', i.insurance_date, i.policy_cancellation_date) <= {{early_days}}) AS early
  FROM silver_insurance i LEFT JOIN v_disb d ON d.lan = i.lan GROUP BY ALL),
brx AS (
  SELECT branch_code, 'branch', NULL, NULL, branch_code, NULL::DATE, NULL::DECIMAL(18,2),
         round(100.0 * early / n, 1) || '% of policies cancelled within ' || {{early_days}} || ' days', 'High'
  FROM br WHERE n >= {{min_items}} AND 100.0 * early / n > {{early_pct}}),
pm AS (
  SELECT scheme_date, count(*) AS n FROM silver_scheme_enrolments
  WHERE scheme_type = 'PMJJBY' AND NOT coalesce(reversal_flag, FALSE) GROUP BY ALL),
spike AS (
  SELECT 'PMJJBY|' || year(a.scheme_date), 'date', NULL, NULL, NULL, min(a.scheme_date), NULL::DECIMAL(18,2),
         'PMJJBY enrolments spike at the start of the Jun-Aug (41) season', 'Medium'
  FROM pm a WHERE month(a.scheme_date) = 6 AND day(a.scheme_date) <= 5
  GROUP BY year(a.scheme_date)
  HAVING sum(a.n) >= {{min_spike}} AND sum(a.n) > {{spike_ratio}} * greatest(1, (SELECT sum(n) FROM pm b WHERE month(b.scheme_date) = 5
         AND day(b.scheme_date) >= 27 AND year(b.scheme_date) = year(min(a.scheme_date)))))
SELECT * FROM pol UNION ALL SELECT * FROM brx UNION ALL SELECT * FROM spike
