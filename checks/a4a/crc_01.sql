-- CRC-01 Orphan records: LANs in reports 3, 4, 6 and 9 not in the portfolio file, and
-- customers in reports 1, 3, 7, 9, 10 and 11 not in the Customer Master.
-- requires: portfolio, customer_master|disbursements|collections|charges|insurance
-- partial: customer_master, disbursements, collections, charges, insurance, accounts_opened, scheme_enrolments, complaints
-- population: SELECT count(*) FROM silver_collections
WITH lans AS (SELECT DISTINCT lan FROM v_portfolio),
custs AS (SELECT DISTINCT customer_id FROM v_customer_m),
o AS (
  SELECT 'disbursements' AS report, 'lan' AS key_type, lan AS k, lan, NULL AS customer_id,
         sum(disbursement_amount) AS value, min(_row_no) AS rn
  FROM silver_disbursements WHERE lan NOT IN (SELECT lan FROM lans) GROUP BY ALL
  UNION ALL SELECT 'collections', 'lan', lan, lan, NULL,
         sum(collection_amount * coll_fee_pct(dpd_month_start, collected_by) / 100), min(_row_no)
  FROM silver_collections WHERE lan IS NOT NULL AND lan NOT IN (SELECT lan FROM lans) GROUP BY ALL
  UNION ALL SELECT 'charges', 'lan', lan, lan, NULL,
         sum(charge_amount * charges_share_pct() / 100), min(_row_no)
  FROM silver_charges WHERE lan NOT IN (SELECT lan FROM lans) GROUP BY ALL
  UNION ALL SELECT 'insurance', 'lan', lan, lan, NULL, sum(insurance_fee(insurance_type)), min(_row_no)
  FROM silver_insurance WHERE lan IS NOT NULL AND lan NOT IN (SELECT lan FROM lans) GROUP BY ALL
  UNION ALL SELECT 'portfolio', 'customer', customer_id, NULL, customer_id, NULL, min(_row_no)
  FROM v_portfolio WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL
  UNION ALL SELECT 'disbursements', 'customer', customer_id, NULL, customer_id, NULL, min(_row_no)
  FROM silver_disbursements WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL
  UNION ALL SELECT 'accounts_opened', 'customer', customer_id, NULL, customer_id,
         sum(account_fee(account_type, opening_amount)), min(_row_no)
  FROM silver_accounts_opened WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL
  UNION ALL SELECT 'insurance', 'customer', customer_id, NULL, customer_id,
         sum(insurance_fee(insurance_type)), min(_row_no)
  FROM silver_insurance WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL
  UNION ALL SELECT 'scheme_enrolments', 'customer', customer_id, NULL, customer_id,
         sum(scheme_fee(scheme_type, scheme_date)), min(_row_no)
  FROM silver_scheme_enrolments WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL
  UNION ALL SELECT 'complaints', 'customer', customer_id, NULL, customer_id, NULL, min(_row_no)
  FROM silver_complaints WHERE customer_id NOT IN (SELECT customer_id FROM custs) AND EXISTS (SELECT 1 FROM custs) GROUP BY ALL)
SELECT report || '|' || k AS entity_id, key_type AS entity_type, lan, customer_id,
       report AS source_report, rn AS source_row_no, value AS amount_at_risk,
       'in ' || report || ' but not in the ' ||
         CASE key_type WHEN 'lan' THEN 'portfolio file' ELSE 'Customer Master' END AS reason,
       CASE WHEN coalesce(value, 0) > 0 THEN 'High' ELSE 'Medium' END AS severity
FROM o
