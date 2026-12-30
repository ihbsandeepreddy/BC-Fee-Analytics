-- NPA-07 NPA tagging date and category on live loans: tagged NPA but counted as Standard,
-- above 90 DPD with no or a late tagging date, and Sub-standard for more than 12 months.
-- RBI (Commercial Banks - Income Recognition, Asset Classification and Provisioning Directions,
-- 2025): an NPA becomes standard only when all arrears of interest and principal are paid.
-- requires: portfolio
-- needs: portfolio.npa_tagging_date, portfolio.dpd
-- population: SELECT count(*) FROM v_portfolio WHERE is_live
-- param late_days = 31
WITH x AS (
  SELECT *, month - CAST(dpd - 91 AS INTEGER) AS crossed_90, CASE
      WHEN npa_tagging_date IS NOT NULL AND npa_flag_removal_date IS NULL AND dpd BETWEEN 1 AND 90
        THEN 'tagged NPA and still in arrears, but at DPD 1 to 90 it is counted as Standard'
      WHEN npa_tagging_date IS NOT NULL AND npa_flag_removal_date IS NULL AND dpd = 0
        THEN 'tagged NPA with no removal date, but DPD is zero and it is counted as Standard'
      WHEN npa_tagging_date IS NULL AND dpd > 90 THEN 'above 90 DPD with no NPA tagging date'
      WHEN dpd > 90 AND npa_tagging_date > month - CAST(dpd - 91 AS INTEGER) + {{late_days}}
        THEN 'tagged NPA more than ' || {{late_days}} || ' days after crossing 90 DPD'
      WHEN npa_category ILIKE 'SUB%' AND npa_tagging_date + INTERVAL 12 MONTH < month
        THEN 'Sub-standard for more than 12 months: should be Doubtful' END AS reason
  FROM v_portfolio WHERE is_live AND closing_pos > 0)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, month AS as_on_date, closing_pos, dpd,
       npa_category, npa_tagging_date, npa_flag_removal_date,
       CASE WHEN dpd > 90 THEN CAST(crossed_90 AS VARCHAR) ELSE 'NPA' END AS expected,
       CASE WHEN dpd > 90 THEN CAST(npa_tagging_date AS VARCHAR) ELSE 'STANDARD' END AS actual,
       CASE WHEN dpd <= 90 THEN closing_pos * base_rate_pct(product_type) / 100 / 12 END AS amount_at_risk, reason,
       CASE WHEN dpd BETWEEN 1 AND 90 OR npa_tagging_date IS NULL THEN 'High' WHEN reason LIKE 'Sub%' THEN 'Low' ELSE 'Medium' END AS severity,
       _load_id AS source_load_id, _row_no AS source_row_no
FROM x WHERE reason IS NOT NULL
QUALIFY row_number() OVER (PARTITION BY lan ORDER BY month DESC, _row_no) = 1
