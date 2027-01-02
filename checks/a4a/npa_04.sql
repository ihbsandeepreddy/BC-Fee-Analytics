-- NPA-04 Vintage curves: 90+DPD % of each tranche (branch x disbursement month) by months
-- since disbursement. Flags a tranche (30+ loans) whose 90+DPD % stayed flat or fell while the
-- middle one of its peers (same product, state and disbursement month) rose.
-- Reads the Portfolio file alone: it has the disbursement date and amount of every loan (the
-- disbursement register's are used where it is loaded). Fully repaid loans leave that file, so
-- an old tranche's % looks high: only tranches of the same age are compared. The change is over the last 3 months,
-- or since the earliest month loaded; the limits are per 3 months and scaled to that period.
-- requires: portfolio
-- months: 2
-- needs: portfolio.dpd, portfolio.disbursement_date, portfolio.disbursement_amount
-- population: SELECT count(DISTINCT product_type || tranche_id) FROM v_tranche
-- param look_back = 3
-- param min_age = 6
-- param min_loans = 30
-- param min_fall = 1
-- param peer_rise = 0.5
-- param age_band = 0
WITH last AS (SELECT max(month) AS month FROM v_months),
base AS (
  SELECT min(m.month) AS month, mdiff(min(m.month), min(l.month)) AS gap
  FROM v_months m, last l WHERE m.month < l.month AND mdiff(m.month, l.month) <= {{look_back}}),
st AS (SELECT branch_code, mode(state ORDER BY state) AS state FROM v_loan GROUP BY branch_code),
t AS (
  SELECT n.month, n.product_type, n.branch_code, n.tranche_id, n.loans, n.dpd90_pct, n.pos_90, st.state,
         mdiff(n.tranche, n.month) AS age, b.gap, o.dpd90_pct AS before, n.dpd90_pct - o.dpd90_pct AS change
  FROM v_tranche n JOIN last l ON l.month = n.month CROSS JOIN base b
  JOIN v_tranche o ON o.month = b.month AND o.product_type = n.product_type AND o.tranche_id = n.tranche_id
  LEFT JOIN st ON st.branch_code = n.branch_code
  WHERE n.loans >= {{min_loans}} AND mdiff(n.tranche, n.month) >= {{min_age}}),
p AS (
  SELECT *, median(change) OVER w AS peer_change, median(dpd90_pct) OVER w AS peer_pct, count(*) OVER w AS peers
  FROM t WINDOW w AS (PARTITION BY product_type, state ORDER BY age
                      RANGE BETWEEN {{age_band}} PRECEDING AND {{age_band}} FOLLOWING EXCLUDE CURRENT ROW))
SELECT product_type || '|' || tranche_id AS entity_id, 'tranche' AS entity_type, month AS as_on_date,
       round(peer_change, 2) AS expected, round(change, 2) AS actual, round(change - peer_change, 2) AS difference,
       branch_code, product_type, state, loans, round(before, 2) AS dpd90_pct_before, round(dpd90_pct, 2) AS dpd90_pct,
       round(peer_pct, 2) AS peer_dpd90_pct, gap AS months_compared, age AS months_on_book, peers,
       '90+DPD % went from ' || round(before, 2) || '% to ' || round(dpd90_pct, 2) || '% in ' || gap
         || ' month(s) while similar tranches rose by ' || round(peer_change, 2) || ' points' AS reason,
       'Medium' AS severity
FROM p
WHERE peers >= 3 AND before > 0 AND change < -{{min_fall}} * gap / {{look_back}}
  AND peer_change > {{peer_rise}} * gap / {{look_back}}
