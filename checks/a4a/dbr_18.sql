-- DBR-18 New loan used to close an old loan.
-- requires: disbursements
-- needs: disbursements.old_total_outstanding
-- partial: portfolio
-- population: SELECT count(*) FROM silver_disbursements
-- param min_dpd = 30
WITH o AS (SELECT lan, max(dpd) AS dpd FROM v_portfolio GROUP BY lan),
x AS (
  SELECT r.*, CASE WHEN regexp_full_match(trim(r.old_lan), '0*') THEN NULL ELSE r.old_lan END AS old_loan FROM silver_disbursements r
  WHERE coalesce(old_total_outstanding, 0) > 0 OR coalesce(old_principal_outstanding, 0) > 0 OR NOT regexp_full_match(trim(r.old_lan), '0*'))
SELECT x.lan AS entity_id, 'lan' AS entity_type, x.lan, customer_id, branch_code, product_type, last_day(disbursement_date) AS as_on_date, disbursement_date, old_loan,
       old_principal_outstanding, old_interest_outstanding, old_net_payable, disbursement_amount AS expected, old_total_outstanding AS actual, o.dpd AS old_loan_dpd,
       old_total_outstanding AS amount_at_risk, 'new loan closes an old loan' AS reason, CASE WHEN o.dpd >= {{min_dpd}} THEN 'High' ELSE 'Medium' END AS severity, _load_id AS source_load_id, _row_no AS source_row_no
FROM x LEFT JOIN o ON o.lan = x.old_loan
