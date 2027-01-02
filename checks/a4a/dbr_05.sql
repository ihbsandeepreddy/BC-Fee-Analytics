-- DBR-05 Branch risk ranking: each branch scored on the exceptions of NPA-02, NPA-03, COL-02,
-- COL-03, DBR-01 and DBR-02 in this run, weighted by the fee earned on the branch's book.
-- Flags the top 10 for visits and borrower confirmation (add 2 at random yourself).
-- requires: portfolio
-- population: SELECT count(DISTINCT branch_code) FROM v_portfolio
-- param top_n = 10
WITH x AS (
  SELECT check_ref, coalesce(json_extract_string(details, '$.branch_code'),
                             CASE WHEN entity_type = 'branch' THEN split_part(entity_id, '|', 1) END) AS branch_code
  FROM v_run_exceptions
  WHERE check_ref IN ('NPA-02', 'NPA-03', 'COL-02', 'COL-03', 'DBR-01', 'DBR-02')),
xb AS (
  SELECT trim(unnest(string_split(branch_code, ','))) AS branch_code, check_ref FROM x WHERE branch_code IS NOT NULL),
br AS (
  SELECT branch_code, min(branch_name) AS branch_name, min(state) AS state,
         sum(closing_pos * base_rate_pct(product_type) / 100 / 12) AS fee
  FROM v_portfolio WHERE month = (SELECT max(month) FROM v_portfolio) GROUP BY ALL),
s AS (
  SELECT b.branch_code, b.branch_name, b.state, b.fee, count(x.check_ref) AS exceptions,
         count(DISTINCT x.check_ref) AS tests, string_agg(DISTINCT x.check_ref, ', ' ORDER BY x.check_ref) AS refs
  FROM br b LEFT JOIN xb x USING (branch_code) GROUP BY ALL),
r AS (
  SELECT *, exceptions * ln(1 + fee) AS score, row_number() OVER (ORDER BY exceptions * ln(1 + fee) DESC) AS rk
  FROM s WHERE exceptions > 0)
SELECT branch_code AS entity_id, 'branch' AS entity_type, branch_code, branch_name, state, rk AS rank,
       exceptions AS actual, tests, refs, round(score, 1) AS score, fee AS amount_at_risk,
       'branch ranked ' || rk || ' on exceptions weighted by fee' AS reason,
       CASE WHEN rk <= 3 THEN 'High' ELSE 'Medium' END AS severity
FROM r WHERE rk <= {{top_n}}
