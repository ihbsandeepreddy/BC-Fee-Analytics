-- CTT-08 Branches whose overdue loans improve far more than others.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd
-- population: SELECT count(DISTINCT branch_code) FROM v_moves
-- param sd_limit = 3
-- param min_loans = 20
WITH r AS (SELECT * FROM (VALUES ('DPD 0', 0), ('DPD 1-30', 1), ('DPD 31-60', 2), ('DPD 61-90', 3), ('DPD above 90', 4)) t(bucket, n)),
b AS (
  SELECT branch_code, month, prev_month, sum(loans) AS overdue, coalesce(sum(loans) FILTER (WHERE t.n < f.n), 0) AS improved,
         sum(pos_before) FILTER (WHERE t.n < f.n) AS pos, 100.0 * coalesce(sum(loans) FILTER (WHERE t.n < f.n), 0) / sum(loans) AS pct
  FROM v_moves v JOIN r f ON f.bucket = v.moved_from LEFT JOIN r t ON t.bucket = v.moved_to WHERE f.n > 0 GROUP BY ALL),
s AS (SELECT month, avg(pct) AS mu, stddev_samp(pct) AS sd FROM b WHERE overdue >= {{min_loans}} GROUP BY ALL)
SELECT branch_code || '|' || CAST(b.month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, b.month AS as_on_date, prev_month AS compared_with, overdue AS overdue_last_month, improved, round(mu, 1) AS expected, round(pct, 1) AS actual,
       round(pct - mu, 1) AS difference, pos AS amount_at_risk, 'overdue loans improved far more than in other branches' AS reason, 'Medium' AS severity
FROM b JOIN s ON s.month = b.month WHERE overdue >= {{min_loans}} AND sd > 0 AND pct > mu + {{sd_limit}} * sd
