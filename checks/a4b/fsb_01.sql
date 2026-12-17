-- FSB-01 Evergreening through fresh loans (supports the Bank's NPA): loans at 60+ DPD closed within 7 days of a
-- new loan to the same customer, the same HOUSEHOLD_ID, or a customer sharing a mobile or bank
-- account (or OLD_LAN). Flags repayment at 80-100% of the new loan; quarter-end cases are High.
-- requires: portfolio, disbursements, collections
-- population: SELECT count(DISTINCT lan) FROM v_portfolio WHERE dpd >= 60
-- param min_dpd = 60
-- param window_days = 7
-- param min_ratio_pct = 80
-- param max_ratio_pct = 100
WITH od AS (
  SELECT p.lan, p.customer_id, p.branch_code, p.month, p.dpd, p.closing_pos
  FROM v_portfolio p WHERE p.dpd >= {{min_dpd}}),
pay AS (
  SELECT o.lan, o.customer_id, o.branch_code, o.dpd, c.receipt_date, c.collection_amount, c.receipt_id
  FROM od o JOIN v_coll c ON c.lan = o.lan AND NOT c.is_reversed
   AND c.month = last_day(o.month + INTERVAL 1 MONTH)),
cust AS (SELECT customer_id, household_id, mobile_number_masked, bank_account_number_masked FROM v_customer),
link AS (
  SELECT p.*, d.lan AS new_lan, d.disbursement_date, d.disbursement_amount, d.customer_id AS new_customer,
         CASE WHEN d.old_lan = p.lan THEN 'OLD_LAN'
              WHEN d.customer_id = p.customer_id THEN 'same customer'
              WHEN a.household_id = b.household_id THEN 'same household'
              ELSE 'shared mobile or bank account' END AS link
  FROM pay p JOIN v_disb d ON d.lan <> p.lan
   AND p.receipt_date BETWEEN d.disbursement_date AND d.disbursement_date + INTERVAL ({{window_days}}) DAY
  LEFT JOIN cust a ON a.customer_id = p.customer_id
  LEFT JOIN cust b ON b.customer_id = d.customer_id
  WHERE d.old_lan = p.lan OR d.customer_id = p.customer_id OR a.household_id = b.household_id
     OR a.mobile_number_masked = b.mobile_number_masked
     OR a.bank_account_number_masked = b.bank_account_number_masked)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, new_lan, link,
       receipt_date AS as_on_date, disbursement_amount AS expected, collection_amount AS actual,
       round(100.0 * collection_amount / disbursement_amount, 1) AS difference,
       collection_amount AS amount_at_risk,
       'overdue loan (' || dpd || ' DPD) repaid ' || round(100.0 * collection_amount / disbursement_amount)
         || '% from a new loan (' || link || ')' AS reason,
       CASE WHEN month(receipt_date) IN (3, 6, 9, 12) THEN 'High' ELSE 'Medium' END AS severity
FROM link
WHERE 100.0 * collection_amount / disbursement_amount BETWEEN {{min_ratio_pct}} AND {{max_ratio_pct}}
