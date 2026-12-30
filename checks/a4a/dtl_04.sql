-- DTL-04 Original tenure vs the tenure computed from the sanction date to the maturity date,
-- in periods of the repayment frequency. Low when the tenure agrees from the disbursement date:
-- the gap is then only the time between sanction and disbursement.
-- requires: portfolio
-- needs: portfolio.original_tenure, portfolio.maturity_date, portfolio.emi_frequency
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param tolerance_days = 31
WITH p AS (
  SELECT *, CASE upper(left(trim(emi_frequency), 1)) WHEN 'W' THEN 7 WHEN 'F' THEN 14 WHEN 'B' THEN 14 WHEN 'M' THEN 30.4375 WHEN 'Q' THEN 91.3125 END AS period_days, coalesce(sanctioned_date, disbursement_date) AS start_date
  FROM v_portfolio WHERE is_live AND maturity_date IS NOT NULL),
x AS (
  SELECT *, days(start_date, maturity_date) - original_tenure * period_days AS gap,
         days(disbursement_date, maturity_date) - original_tenure * period_days AS gap_disb
  FROM p WHERE period_days IS NOT NULL)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date,
       sanctioned_date, disbursement_date, maturity_date, emi_frequency,
       original_tenure AS expected, round(days(start_date, maturity_date) / period_days, 1) AS actual,
       round(days(start_date, maturity_date) / period_days - original_tenure, 1) AS difference,
       round(days(disbursement_date, maturity_date) / period_days, 1) AS tenure_from_disbursement,
       closing_pos AS amount_at_risk,
       CASE WHEN coalesce(original_tenure, 0) <= 0 THEN 'original tenure is blank or zero'
            WHEN abs(gap_disb) <= {{tolerance_days}}
              THEN 'tenure from the sanction date differs, but agrees from the disbursement date'
            WHEN period_days > 7 AND abs(days(start_date, maturity_date) - original_tenure * 7) <= {{tolerance_days}}
              THEN 'tenure is in weeks but the repayment frequency is ' || emi_frequency
            WHEN period_days = 7 AND abs(days(start_date, maturity_date) - original_tenure * 30.4375) <= {{tolerance_days}}
              THEN 'tenure is in months but the repayment frequency is ' || emi_frequency
            WHEN gap > 0 THEN 'maturity date later than the original tenure gives'
            ELSE 'maturity date earlier than the original tenure gives' END AS reason,
       CASE WHEN abs(gap_disb) <= {{tolerance_days}} AND original_tenure > 0 THEN 'Low'
            WHEN gap > 0 AND dpd <= 90 THEN 'High' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE coalesce(original_tenure, 0) <= 0
   OR abs(gap) > {{tolerance_days}}
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
