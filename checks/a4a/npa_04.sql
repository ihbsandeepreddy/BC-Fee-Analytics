-- NPA-04 Vintage curves: 90+DPD % of each tranche (branch x disbursement month) by months
-- since disbursement. Flags a tranche (30+ loans) whose 90+DPD % fell by more than 1 point
-- over the last 3 months while the median of its product's other tranches of the same age rose.
-- A tranche is one branch's loans disbursed in one month (the fee computation's grain).
-- requires: portfolio
-- population: SELECT count(DISTINCT product_type || tranche_id) FROM v_tranche
-- param look_back = 3
-- param min_age = 6
-- param min_loans = 30
-- param min_fall = 1
WITH t AS (
  SELECT product_type, branch_code, tranche_id, tranche, month, loans, dpd90_pct, mdiff(tranche, month) AS age,
         lag(dpd90_pct, {{look_back}}) OVER (PARTITION BY product_type, tranche_id ORDER BY month) AS before
  FROM v_tranche),
latest AS (
  SELECT * FROM t WHERE month = (SELECT max(month) FROM v_tranche) AND age >= {{min_age}} AND loans >= {{min_loans}}
    AND before IS NOT NULL),
peer AS (
  SELECT a.product_type, a.tranche_id, median(b.dpd90_pct - b.before) AS peer_change, count(*) AS peers
  FROM latest a JOIN latest b ON b.product_type = a.product_type AND b.tranche_id <> a.tranche_id
   AND abs(b.age - a.age) <= 3
  GROUP BY ALL)
SELECT l.product_type || '|' || l.tranche_id AS entity_id, 'tranche' AS entity_type,
       l.month AS as_on_date, round(p.peer_change, 2) AS expected, round(l.dpd90_pct - l.before, 2) AS actual,
       l.branch_code, l.dpd90_pct, l.age AS months_on_book, p.peers,
       'tranche 90+DPD % improved while its peers worsened' AS reason, 'Medium' AS severity
FROM latest l JOIN peer p USING (product_type, tranche_id)
WHERE p.peers >= 3 AND p.peer_change > 0.5 AND l.dpd90_pct - l.before < -{{min_fall}}
