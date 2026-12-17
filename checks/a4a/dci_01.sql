-- DCI-01 Control totals: each report's record count and main amount by month, agreed to
-- the control totals our team took from the Bank's system (report CT).
-- requires: control_totals
-- population: SELECT count(*) FROM silver_control_totals
-- param amount_tolerance_pct = 0.1
WITH ours AS (
  SELECT '1' AS report_no, month AS report_month, count(*) AS n, sum(closing_pos) AS amt
  FROM v_portfolio GROUP BY ALL
  UNION ALL SELECT '2', month, count(*), NULL FROM v_customer_m GROUP BY ALL
  UNION ALL SELECT '3', last_day(disbursement_date), count(*), sum(disbursement_amount)
  FROM silver_disbursements GROUP BY ALL
  UNION ALL SELECT '4', last_day(receipt_date), count(*), sum(collection_amount)
  FROM silver_collections GROUP BY ALL
  UNION ALL SELECT '5', last_day(event_date), count(*), sum(event_amount)
  FROM silver_loan_events GROUP BY ALL
  UNION ALL SELECT '6', last_day(charge_date), count(*), sum(charge_amount)
  FROM silver_charges GROUP BY ALL
  UNION ALL SELECT '7', last_day(account_opening_date), count(*), sum(opening_amount)
  FROM silver_accounts_opened GROUP BY ALL
  UNION ALL SELECT '8', last_day(transaction_date), count(*), sum(transaction_amount)
  FROM silver_cash_transactions GROUP BY ALL
  UNION ALL SELECT '9', last_day(insurance_date), count(*), NULL FROM silver_insurance GROUP BY ALL
  UNION ALL SELECT '10', last_day(scheme_date), count(*), NULL
  FROM silver_scheme_enrolments GROUP BY ALL
  UNION ALL SELECT '11', last_day(complaint_date), count(*), NULL
  FROM silver_complaints GROUP BY ALL)
SELECT ct.report_no || '|' || CAST(last_day(ct.report_month) AS VARCHAR) AS entity_id,
       'report' AS entity_type, last_day(ct.report_month) AS as_on_date,
       ct.record_count AS expected, coalesce(o.n, 0) AS actual,
       coalesce(o.n, 0) - ct.record_count AS difference,
       ct.amount_total AS system_amount, o.amt AS file_amount,
       abs(coalesce(o.amt, 0) - coalesce(ct.amount_total, o.amt, 0)) AS amount_at_risk,
       CASE WHEN coalesce(o.n, 0) <> ct.record_count THEN 'record count differs'
            ELSE 'amount differs by more than the tolerance' END AS reason,
       CASE WHEN coalesce(o.n, 0) < ct.record_count THEN 'High' ELSE 'Medium' END AS severity,
       ct._row_no AS source_row_no, 'control_totals' AS source_report
FROM silver_control_totals ct
LEFT JOIN ours o ON o.report_no = ct.report_no AND o.report_month = last_day(ct.report_month)
WHERE coalesce(o.n, 0) <> ct.record_count
   OR (ct.amount_total IS NOT NULL
       AND abs(coalesce(o.amt, 0) - ct.amount_total)
           > abs(ct.amount_total) * {{amount_tolerance_pct}} / 100)
