-- ATC-19 Processing fee against similar loans.
-- requires: disbursements
-- needs: disbursements.processing_fee, disbursements.disbursement_amount
-- population: SELECT count(*) FROM silver_disbursements WHERE processing_fee IS NOT NULL
-- param max_points = 0.15
-- param min_loans = 20
-- param small_loan = 50000
WITH x AS (
  SELECT *, 100.0 * processing_fee / disbursement_amount AS pct,
         coalesce(product_type, '') AS prod, ceil(disbursement_amount / 10000) AS band
  FROM silver_disbursements WHERE processing_fee IS NOT NULL AND disbursement_amount > 0),
u AS (SELECT prod, band, mode(round(pct, 2) ORDER BY round(pct, 2)) AS usual, count(*) AS n FROM x GROUP BY ALL),
y AS (
  SELECT x.*, u.usual, concat_ws('; ',
    CASE WHEN u.n >= {{min_loans}} AND processing_fee <= 0 AND u.usual > 0 THEN 'no processing fee, though similar loans pay ' || u.usual || '%'
         WHEN u.n >= {{min_loans}} AND abs(pct - u.usual) > {{max_points}} THEN 'processing fee of ' || round(pct, 2) || '% where similar loans pay ' || u.usual || '%' END,
    CASE WHEN processing_fee > 0 AND disbursement_amount <= {{small_loan}} THEN 'fee charged on a small loan: check the priority sector tag' END) AS reason
  FROM x JOIN u USING (prod, band))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, disbursement_amount, round(usual * disbursement_amount / 100, 2) AS expected, processing_fee AS actual,
       round(processing_fee - usual * disbursement_amount / 100, 2) AS difference,
       CASE WHEN reason LIKE '%small loan%' THEN processing_fee ELSE abs(round(processing_fee - usual * disbursement_amount / 100, 2)) END AS amount_at_risk, reason,
       CASE WHEN reason LIKE '%small loan%' THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM y WHERE reason <> ''
