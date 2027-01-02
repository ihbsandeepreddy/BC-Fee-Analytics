-- DCI-13 Repeated or unusual loan and application numbers.
-- requires: disbursements
-- population: SELECT count(*) FROM silver_disbursements
-- param max_share_pct = 1
WITH r AS (
  SELECT *, count(*) OVER (PARTITION BY lan) AS n_rows,
         hash(*COLUMNS(lambda c: NOT starts_with(c, '_'))) AS same,
         translate(upper(lan), '012345678BCDEFGHIJKLMNOPQRSTUVWXYZ', '999999999AAAAAAAAAAAAAAAAAAAAAAAAA') AS pattern
  FROM silver_disbursements WHERE lan IS NOT NULL),
p AS (SELECT pattern, count(*) AS n, 100.0 * count(*) / sum(count(*)) OVER () AS pct FROM r GROUP BY pattern),
a AS (
  SELECT application_number, count(DISTINCT lan) AS loans FROM silver_disbursements
  WHERE application_number IS NOT NULL AND application_number <> '0' GROUP BY ALL HAVING count(DISTINCT lan) > 1),
x AS (
  SELECT r.*, a.loans AS loans_of_application, p.pct, (SELECT arg_max(pattern, n) FROM p) AS usual,
         count(*) OVER (PARTITION BY r.lan, r.same) AS copies
  FROM r JOIN p USING (pattern) LEFT JOIN a USING (application_number)
  WHERE r.n_rows > 1 OR a.loans > 1),
y AS (
  SELECT *, concat_ws('; ',
    CASE WHEN n_rows > 1 AND copies = n_rows THEN 'loan number repeated ' || n_rows || ' times, all rows the same'
         WHEN n_rows > 1 THEN 'loan number repeated ' || n_rows || ' times with different details' END,
    CASE WHEN loans_of_application > 1 THEN 'application number on ' || loans_of_application || ' loans' END) AS reason
  FROM x)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, 1 AS expected, n_rows AS actual, pattern, usual AS usual_pattern,
       application_number, (n_rows - 1) * disbursement_amount AS repeated_amount, disbursement_amount AS amount_at_risk, reason,
       'High' AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM y QUALIFY row_number() OVER (PARTITION BY lan ORDER BY _row_no) = 1
UNION ALL
SELECT 'pattern|' || pattern, 'code', NULL, NULL, NULL, NULL, NULL, NULL, 0, n, pattern, (SELECT arg_max(pattern, n) FROM p), NULL, NULL, NULL,
       'loan numbers of this pattern do not look like the others', 'Low', NULL, NULL
FROM p WHERE pct <= {{max_share_pct}}
