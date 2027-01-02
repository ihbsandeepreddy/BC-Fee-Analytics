-- DTL-10 Dates in the Disbursement register.
-- requires: disbursements
-- needs: disbursements.disbursement_date
-- population: SELECT count(*) FROM silver_disbursements
-- param max_days = 15
WITH x AS (
  SELECT *, days(submission_date, disbursement_date) AS gap,
         count(submission_date) OVER () > 0 AS has_submission,
         regexp_replace(disbursement_month, '[^0-9]', '', 'g') AS ym
  FROM silver_disbursements),
y AS (
  SELECT *, concat_ws('; ',
    CASE WHEN disbursement_date IS NULL THEN 'disbursement date is blank' END,
    CASE WHEN gap < 0 THEN 'submitted after the loan was paid out' END,
    CASE WHEN gap > {{max_days}} THEN 'paid out ' || gap || ' days after submission' END,
    CASE WHEN has_submission AND submission_date IS NULL THEN 'no submission date' END,
    CASE WHEN center_creation_date > disbursement_date THEN 'centre created after the loan was paid out' END,
    CASE WHEN length(ym) = 6 AND ym <> strftime(disbursement_date, '%Y%m') THEN 'disbursement month ' || ym || ' is not the month of the date' END) AS reason
  FROM x),
f AS (SELECT count(*) AS n FROM silver_disbursements WHERE center_creation_date < DATE '1990-01-01')
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, submission_date, center_creation_date, disbursement_month, NULL::BIGINT AS loans, disbursement_amount AS amount_at_risk, reason,
       CASE WHEN gap < 0 OR center_creation_date > disbursement_date OR disbursement_date IS NULL OR reason LIKE '%not the month%' THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM y WHERE reason <> ''
UNION ALL
SELECT 'disbursements.center_creation_date|filler', 'column', NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, n, NULL,
       'centre creation date holds a filler year (before 1990)', 'Low', NULL, NULL FROM f WHERE n > 0
