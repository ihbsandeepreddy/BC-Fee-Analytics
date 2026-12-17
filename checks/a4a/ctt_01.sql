-- CTT-01 Independent revenue expectation: for each stream and month, expected fee = this
-- month's volume x the fee per unit of volume booked over the previous 3 months (median, at least 2 months) (volume:
-- average Standard AUM for F1 / F3 / F7, 90+DPD collections for F2, net charges for F4,
-- accounts and transactions for F5, policies for F6, enrolments for F8). Flags months
-- where the booked fee differs from the expectation by more than the threshold and 10%.
-- requires: portfolio, fee_ledger
-- population: SELECT count(*) FROM v_fee_booked WHERE fee_month BETWEEN {{fy_start}} AND {{fy_end}}
-- param tolerance_pct = 10
WITH vol AS (
  SELECT month, CASE WHEN product_type IN ('MFI', 'BMS') THEN 'F1' WHEN product_type = 'BSS' THEN 'F3' ELSE 'F7' END AS fee_code,
         sum(avg_std * days) AS v FROM v_std_aum GROUP BY ALL
  UNION ALL SELECT month, 'F2', sum(collection_amount) FROM v_coll WHERE NOT is_reversed AND dpd_month_start > 90 GROUP BY ALL
  UNION ALL SELECT last_day(charge_date), 'F4', sum(charge_amount - coalesce(waiver_amount, 0) - coalesce(refund_amount, 0)) FROM silver_charges GROUP BY ALL
  UNION ALL SELECT m, 'F5', sum(n) FROM (
      SELECT last_day(account_opening_date) AS m, count(*) AS n FROM silver_accounts_opened GROUP BY ALL
      UNION ALL SELECT last_day(transaction_date), count(*) FROM silver_cash_transactions GROUP BY ALL) GROUP BY m
  UNION ALL SELECT last_day(insurance_date), 'F6', count(*) FROM silver_insurance GROUP BY ALL
  UNION ALL SELECT last_day(scheme_date), 'F8', count(*) FROM silver_scheme_enrolments GROUP BY ALL),
j AS (
  SELECT b.fee_month, b.fee_code, b.booked_fee, v.v,
         b.booked_fee / nullif(v.v, 0) AS unit
  FROM v_fee_booked b JOIN vol v ON v.month = b.fee_month AND v.fee_code = b.fee_code),
e AS (
  SELECT *, median(unit) OVER (PARTITION BY fee_code ORDER BY fee_month ROWS BETWEEN 3 PRECEDING AND 1 PRECEDING) AS prior_unit,
         count(unit) OVER (PARTITION BY fee_code ORDER BY fee_month ROWS BETWEEN 3 PRECEDING AND 1 PRECEDING) AS n_prior
  FROM j)
SELECT CAST(fee_month AS VARCHAR) || '|' || fee_code AS entity_id, 'stream_month' AS entity_type,
       fee_month AS as_on_date, round(v * prior_unit, 2) AS expected, booked_fee AS actual,
       round(booked_fee - v * prior_unit, 2) AS difference, abs(round(booked_fee - v * prior_unit, 2)) AS amount_at_risk,
       round(100.0 * (booked_fee - v * prior_unit) / nullif(v * prior_unit, 0), 1) AS difference_pct,
       'booked fee differs from the volume-based expectation' AS reason,
       CASE WHEN booked_fee > v * prior_unit THEN 'High' ELSE 'Medium' END AS severity
FROM e
WHERE n_prior >= 2 AND fee_month BETWEEN {{fy_start}} AND last_day({{fy_end}})
  AND abs(booked_fee - v * prior_unit) > {{threshold}}
  AND abs(booked_fee - v * prior_unit) > abs(v * prior_unit) * {{tolerance_pct}} / 100
