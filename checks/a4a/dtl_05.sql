-- DTL-05 Matured loans and months left: live loans past the maturity date with principal due,
-- whose DPD is lower than the days since maturity; and BALANCE_TENURE / MOB that do not fit the
-- loan's dates, as one line per problem and month (these come from the system, not from one loan).
-- requires: portfolio
-- needs: portfolio.maturity_date
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param tolerance_days = 31
SELECT * FROM (
  SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date,
         maturity_date, closing_pos, days(maturity_date, month) AS expected, dpd AS actual,
         dpd - days(maturity_date, month) AS difference, NULL::BIGINT AS loans,
         CASE WHEN dpd <= 90 THEN closing_pos * base_rate_pct(product_type) / 100 / 12 END AS amount_at_risk,
         CASE WHEN dpd = 0 THEN 'matured with principal due but shown with no days past due'
              ELSE 'DPD is lower than the days since the maturity date' END AS reason,
         CASE WHEN dpd <= 90 AND days(maturity_date, month) > 90 THEN 'High' WHEN dpd <= 90 THEN 'Medium' ELSE 'Low' END AS severity,
         _load_id AS source_load_id, _row_no AS source_row_no
  FROM v_portfolio
  WHERE is_live AND closing_pos > 0 AND dpd + {{tolerance_days}} < days(maturity_date, month)
  QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1)
UNION ALL
SELECT 'portfolio|' || what || '|' || month, 'column', NULL, NULL, NULL, NULL, month, NULL, sum(closing_pos), 0, count(*), count(*), count(*),
       NULL, what, CASE WHEN what LIKE '%already gone by' THEN 'High' ELSE 'Medium' END, NULL, NULL
FROM (
  SELECT month, closing_pos, unnest(list_filter([
    CASE WHEN balance_tenure > original_tenure THEN 'balance tenure above the original tenure' END,
    CASE WHEN NOT by_gone AND balance_tenure = 0 AND closing_pos > 0 AND maturity_date > month THEN 'balance tenure is zero before maturity with principal due' END,
    CASE WHEN by_gone AND balance_tenure > 0 AND maturity_date > month
              AND abs(balance_tenure - days(disbursement_date, month) / instalment_days(emi_frequency))
                < abs(balance_tenure - days(month, maturity_date) / instalment_days(emi_frequency))
         THEN 'balance tenure should be the remaining tenure but agrees to the instalments already gone by' END,
    CASE WHEN by_gone AND balance_tenure = 0 AND mdiff(disbursement_date, month) > 1 THEN 'balance tenure is zero although it goes up with time on the other loans, for loans older than a month' END,
    CASE WHEN abs(mob - mdiff(disbursement_date, month)) > 1 THEN 'months on book do not agree to the disbursement date' END],
    lambda v: v IS NOT NULL)) AS what
  FROM v_portfolio, v_tenure WHERE is_live)
GROUP BY what, month
