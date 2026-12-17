-- CTT-02 Why revenue moved: each quarter's change in booked fee by stream, split into what our
-- recomputation explains (volume, Standard share, slab, product mix and new fee lines all
-- flow through it) and the rest. Flags movements the drivers do not explain. Ask management
-- for their explanation first, then compare.
-- requires: fee_ledger, portfolio
-- population: SELECT count(DISTINCT date_trunc('quarter', fee_month)) FROM v_fee_booked
WITH q AS (
  SELECT date_trunc('quarter', fee_month)::DATE AS quarter, fee_code,
         sum(booked_fee) AS booked, sum(recomputed_fee) AS recomputed
  FROM v_fee_compare WHERE fee_code <> 'F9' GROUP BY ALL),
d AS (
  SELECT *, booked - lag(booked) OVER w AS booked_change, recomputed - lag(recomputed) OVER w AS explained
  FROM q WINDOW w AS (PARTITION BY fee_code ORDER BY quarter))
SELECT CAST(quarter AS VARCHAR) || '|' || fee_code AS entity_id, 'stream_quarter' AS entity_type,
       last_day(quarter + INTERVAL 2 MONTH) AS as_on_date, round(explained, 2) AS expected,
       round(booked_change, 2) AS actual, round(booked_change - explained, 2) AS difference,
       abs(round(booked_change - explained, 2)) AS amount_at_risk,
       'quarterly movement in booked fee not explained by volume, mix and slab' AS reason,
       CASE WHEN booked_change > explained THEN 'High' ELSE 'Medium' END AS severity
FROM d
WHERE booked_change IS NOT NULL AND quarter BETWEEN {{fy_start}} AND {{fy_end}}
  AND abs(booked_change - coalesce(explained, 0)) > {{threshold}}
