-- NPA-06 DPD agrees with the DPD bucket, stage, highest DPD, loan status and overdue amounts of
-- the same row. High when another field says more than 90 days and DPD keeps the loan Standard.
-- requires: portfolio
-- needs: portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
WITH p AS (
  SELECT *, CASE WHEN dpd_bucketing ILIKE '%current%' THEN 0 WHEN dpd_bucketing LIKE '%>%' THEN try_cast(regexp_extract(dpd_bucketing, '(\d+)', 1) AS INTEGER) + 1
           WHEN regexp_matches(dpd_bucketing, '\d+\D+\d+') THEN try_cast(regexp_extract(dpd_bucketing, '(\d+)\D+(\d+)', 1) AS INTEGER) END AS dpd_lo,
         CASE WHEN dpd_bucketing ILIKE '%current%' THEN 0 WHEN dpd_bucketing LIKE '%>%' THEN 1000000
           WHEN regexp_matches(dpd_bucketing, '\d+\D+\d+') THEN try_cast(regexp_extract(dpd_bucketing, '(\d+)\D+(\d+)', 2) AS INTEGER) END AS dpd_hi,
         CASE WHEN stage ILIKE '%current%' THEN 0 WHEN stage LIKE '%>%' THEN try_cast(regexp_extract(stage, '(\d+)', 1) AS INTEGER) + 1
           WHEN regexp_matches(stage, '\d+\D+\d+') THEN try_cast(regexp_extract(stage, '(\d+)\D+(\d+)', 1) AS INTEGER) END AS sta_lo,
         CASE WHEN stage ILIKE '%current%' THEN 0 WHEN stage LIKE '%>%' THEN 1000000
           WHEN regexp_matches(stage, '\d+\D+\d+') THEN try_cast(regexp_extract(stage, '(\d+)\D+(\d+)', 2) AS INTEGER) END AS sta_hi
  FROM v_portfolio WHERE is_live),
x AS (
  SELECT *, concat_ws('; ',
    CASE WHEN dpd NOT BETWEEN dpd_lo AND dpd_hi THEN 'DPD does not fall in the DPD bucket' END,
    CASE WHEN dpd NOT BETWEEN sta_lo AND sta_hi THEN 'DPD does not fall in the stage' END,
    CASE WHEN dpd > max_dpd THEN 'DPD above the highest DPD' END,
    CASE WHEN upper(trim(loan_status)) = 'NORMAL' AND dpd > 0 THEN 'loan status Normal with days past due' END,
    CASE WHEN upper(trim(loan_status)) LIKE 'ARREAR%' AND dpd = 0 THEN 'loan status Arrear with no days past due' END,
    CASE WHEN dpd = 0 AND coalesce(drs_pos, 0) + coalesce(drs_int, 0) > 1 THEN 'amount overdue with no days past due' END,
    CASE WHEN dpd > 0 AND drs_pos + drs_int <= 0 THEN 'days past due with no amount overdue' END) AS reason,
    dpd <= 90 AND (coalesce(dpd_lo, 0) > 90 OR coalesce(sta_lo, 0) > 90) AS hides_npa
  FROM p)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, closing_pos,
       coalesce(dpd_bucketing, stage) AS expected, dpd AS actual, dpd_bucketing, stage, max_dpd, loan_status, drs_pos, drs_int,
       CASE WHEN hides_npa THEN closing_pos * base_rate_pct(product_type) / 100 / 12 END AS amount_at_risk, reason,
       CASE WHEN hides_npa THEN 'High' WHEN reason LIKE '%no days past due%' THEN 'Medium' ELSE 'Low' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE reason <> ''
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
