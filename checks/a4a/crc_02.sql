-- CRC-02 Disbursements reach the portfolio: every loan disbursed in the period is in the
-- month-end portfolio (with CLOSING_POS not above DISBURSEMENT_AMOUNT) and has a
-- processing fee row in report 6.
-- requires: disbursements, portfolio
-- partial: charges
-- population: SELECT count(*) FROM silver_disbursements WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
WITH d AS (
  SELECT * FROM silver_disbursements
  WHERE disbursement_date BETWEEN {{fy_start}} AND {{fy_end}}
    AND last_day(disbursement_date) <= (SELECT max(month) FROM v_portfolio)),
first_pf AS (
  SELECT lan, min(month) AS first_month, max(closing_pos) AS max_pos FROM v_portfolio GROUP BY lan),
fee AS (SELECT DISTINCT lan FROM silver_charges WHERE charge_type = 'PROCESSING_FEE')
SELECT d.lan AS entity_id, 'lan' AS entity_type, d.lan, d.branch_code, d.product_type,
       last_day(d.disbursement_date) AS as_on_date, d.disbursement_amount AS amount_at_risk,
       d.disbursement_amount AS expected, p.max_pos AS actual,
       CASE WHEN p.lan IS NULL THEN 'disbursed loan not in the portfolio file'
            WHEN p.first_month > last_day(d.disbursement_date + INTERVAL 1 MONTH)
              THEN 'added to the portfolio late (first seen ' || CAST(p.first_month AS VARCHAR) || ')'
            WHEN p.max_pos > d.disbursement_amount THEN 'CLOSING_POS above the amount disbursed'
            ELSE 'no processing fee row in report 6' END AS reason,
       CASE WHEN p.lan IS NULL OR p.max_pos > d.disbursement_amount THEN 'High' ELSE 'Medium' END AS severity,
       d._row_no AS source_row_no
FROM d LEFT JOIN first_pf p ON p.lan = d.lan
WHERE p.lan IS NULL
   OR p.first_month > last_day(d.disbursement_date + INTERVAL 1 MONTH)
   OR p.max_pos > d.disbursement_amount
   OR (EXISTS (SELECT 1 FROM fee) AND d.lan NOT IN (SELECT lan FROM fee))
