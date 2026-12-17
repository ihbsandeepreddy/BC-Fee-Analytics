-- FBF-03 Collections recycled from new loans: receipts on 90+DPD loans within 7 days after a
-- new disbursement to the same customer, the same HOUSEHOLD_ID or with OLD_LAN = the loan,
-- of 50% or more of the new loan. Values the collection fee earned on them.
-- requires: collections, disbursements, customer_master
-- population: SELECT count(*) FROM silver_collections WHERE dpd_month_start > 90
-- param window_days = 7
-- param min_ratio_pct = 50
WITH r AS (
  SELECT c.*, p.customer_id FROM v_coll c JOIN v_loan p USING (lan)
  WHERE NOT c.is_reversed AND c.dpd_month_start > 90),
cu AS (SELECT customer_id, household_id FROM v_customer)
SELECT r.receipt_id AS entity_id, 'receipt' AS entity_type, r.lan, r.customer_id, r.branch_code,
       d.lan AS new_lan, r.receipt_date AS as_on_date, d.disbursement_amount AS expected,
       r.collection_amount AS actual, round(100.0 * r.collection_amount / d.disbursement_amount, 1) AS difference,
       r.collection_amount * coll_fee_pct(r.dpd_month_start, r.collected_by) / 100 AS amount_at_risk,
       'collection on a ' || r.dpd_month_start || ' DPD loan paid from a new loan disbursed '
         || CAST(d.disbursement_date AS VARCHAR) AS reason, 'High' AS severity
FROM r JOIN v_disb d ON d.lan <> r.lan
 AND r.receipt_date BETWEEN d.disbursement_date AND d.disbursement_date + INTERVAL ({{window_days}}) DAY
LEFT JOIN cu a ON a.customer_id = r.customer_id LEFT JOIN cu b ON b.customer_id = d.customer_id
WHERE (d.customer_id = r.customer_id OR d.old_lan = r.lan OR a.household_id = b.household_id)
  AND 100.0 * r.collection_amount / d.disbursement_amount >= {{min_ratio_pct}}
