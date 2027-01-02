-- FBF-06 Disbursement dates changed: DISBURSEMENT_DATE and DISBURSEMENT_AMOUNT in the
-- portfolio file against the disbursement register, for every LAN.
-- requires: portfolio, disbursements
-- population: SELECT count(*) FROM silver_disbursements
WITH p AS (
  SELECT lan, any_value(disbursement_date) AS dd, any_value(disbursement_amount) AS da,
         any_value(branch_code) AS branch_code, count(DISTINCT disbursement_date) AS n_dates
  FROM v_portfolio SEMI JOIN silver_disbursements USING (lan) GROUP BY lan)
SELECT r.lan AS entity_id, 'lan' AS entity_type, r.lan, p.branch_code, r.disbursement_date AS as_on_date,
       CAST(r.disbursement_date AS VARCHAR) || ' / ' || r.disbursement_amount AS expected,
       CAST(p.dd AS VARCHAR) || ' / ' || p.da AS actual, p.da - r.disbursement_amount AS difference,
       r.disbursement_amount AS amount_at_risk,
       CASE WHEN last_day(p.dd) <> last_day(r.disbursement_date) THEN 'disbursement moved across a month end'
            WHEN p.dd <> r.disbursement_date OR p.n_dates > 1 THEN 'disbursement date differs'
            ELSE 'disbursement amount differs' END AS reason,
       CASE WHEN last_day(p.dd) <> last_day(r.disbursement_date) THEN 'High' ELSE 'Medium' END AS severity,
       r._row_no AS source_row_no, 'disbursements' AS source_report
FROM silver_disbursements r JOIN p USING (lan)
WHERE p.dd IS DISTINCT FROM r.disbursement_date OR p.da IS DISTINCT FROM r.disbursement_amount OR p.n_dates > 1
