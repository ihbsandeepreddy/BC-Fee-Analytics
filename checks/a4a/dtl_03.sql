-- DTL-03 Loan dates in the wrong order (Portfolio file alone): sanction after disbursement,
-- maturity on or before either, NPA tagging or removal out of order, dates after the
-- REPORT_MONTH, and loans disbursed more than max_gap_days after sanction.
-- requires: portfolio
-- needs: portfolio.disbursement_date
-- population: SELECT count(*) FROM v_portfolio
-- param max_gap_days = 30
WITH x AS (
  SELECT *, CASE
      WHEN sanctioned_date > disbursement_date THEN 'sanction date after disbursement date'
      WHEN maturity_date <= disbursement_date THEN 'maturity date on or before disbursement date'
      WHEN maturity_date <= sanctioned_date THEN 'maturity date on or before sanction date'
      WHEN npa_tagging_date < disbursement_date THEN 'NPA tagging date before disbursement date'
      WHEN npa_flag_removal_date < npa_tagging_date THEN 'NPA removal date before NPA tagging date'
      WHEN greatest(sanctioned_date, npa_tagging_date, npa_flag_removal_date) > month
        THEN 'sanction, NPA tagging or NPA removal date after the REPORT_MONTH'
      WHEN days(sanctioned_date, disbursement_date) > {{max_gap_days}}
        THEN 'disbursed more than ' || {{max_gap_days}} || ' days after sanction' END AS reason
  FROM v_portfolio)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date,
       sanctioned_date, disbursement_date, maturity_date, npa_tagging_date, npa_flag_removal_date,
       CAST(sanctioned_date AS VARCHAR) AS expected, CAST(disbursement_date AS VARCHAR) AS actual,
       days(sanctioned_date, disbursement_date) AS difference, disbursement_amount AS amount_at_risk, reason,
       CASE WHEN reason LIKE 'disbursed more%' THEN 'Medium' ELSE 'High' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE reason IS NOT NULL
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
