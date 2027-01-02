-- CTT-14 Change in the loan mix of a branch.
-- requires: disbursements
-- needs: disbursements.disbursement_amount, disbursements.disbursement_date
-- population: SELECT count(DISTINCT (branch_code, last_day(disbursement_date))) FROM silver_disbursements
-- param min_loans = 20
-- param max_change_pct = 25
-- param max_points = 30
WITH b AS (
  SELECT branch_code, last_day(disbursement_date) AS month, count(*) AS loans, sum(disbursement_amount) AS amount, avg(disbursement_amount) AS size,
         100.0 * count(*) FILTER (WHERE upper(is_existing_client) LIKE 'NEW%') / nullif(count(is_existing_client), 0) AS new_pct,
         100.0 * count(*) FILTER (WHERE disbursement_mode = 'CASH') / nullif(count(disbursement_mode), 0) AS cash_pct,
         100.0 * count(*) FILTER (WHERE processing_fee <= 0) / nullif(count(processing_fee), 0) AS no_fee_pct
  FROM silver_disbursements WHERE branch_code IS NOT NULL AND disbursement_date IS NOT NULL GROUP BY ALL),
x AS (
  SELECT c.*, p.loans AS loans_before, p.size AS size_before, p.new_pct AS new_before, p.cash_pct AS cash_before, p.no_fee_pct AS no_fee_before
  FROM b c JOIN b p ON p.branch_code = c.branch_code AND last_day(p.month + INTERVAL 1 DAY) = c.month
  WHERE c.loans >= {{min_loans}} AND p.loans >= {{min_loans}}),
y AS (
  SELECT *, concat_ws('; ',
    CASE WHEN abs(size - size_before) > size_before * {{max_change_pct}} / 100 THEN 'average loan ' || round(size_before) || ' to ' || round(size) END,
    CASE WHEN abs(new_pct - new_before) > {{max_points}} THEN 'new customers ' || round(new_before) || '% to ' || round(new_pct) || '%' END,
    CASE WHEN abs(cash_pct - cash_before) > {{max_points}} THEN 'cash payouts ' || round(cash_before) || '% to ' || round(cash_pct) || '%' END,
    CASE WHEN abs(no_fee_pct - no_fee_before) > {{max_points}} THEN 'loans without a fee ' || round(no_fee_before) || '% to ' || round(no_fee_pct) || '%' END) AS reason
  FROM x)
SELECT branch_code || '|' || CAST(month AS VARCHAR) AS entity_id, 'branch' AS entity_type, branch_code, month AS as_on_date, loans_before, loans,
       round(size_before, 2) AS expected, round(size, 2) AS actual, round(size - size_before, 2) AS difference, round(new_pct, 1) AS new_customer_pct, round(cash_pct, 1) AS cash_pct,
       round(no_fee_pct, 1) AS no_fee_pct, amount AS amount_at_risk, reason, CASE WHEN reason LIKE '%cash%' THEN 'Medium' ELSE 'Low' END AS severity
FROM y WHERE reason <> ''
