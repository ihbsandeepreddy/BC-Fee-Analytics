-- FBF-01 Ghost borrowers. Signs per loan: (1) customer created on the day of the first loan
-- and the loan paid out in cash; (2) customer shares a KYC number, mobile or bank account with
-- an unrelated customer (different HOUSEHOLD_ID); (3) no receipt ever (first instalment due
-- over 45 days ago), or only cash receipts. Flags loans with 2 or more signs.
-- requires: customer_master, disbursements, collections
-- population: SELECT count(*) FROM silver_disbursements
-- param min_signs = 2
WITH c AS (SELECT * FROM v_customer),
shared AS (
  SELECT DISTINCT a.customer_id FROM c a JOIN c b ON a.customer_id <> b.customer_id
   AND coalesce(a.household_id, a.customer_id) <> coalesce(b.household_id, b.customer_id)
   AND (a.kyc_number_masked = b.kyc_number_masked OR a.mobile_number_masked = b.mobile_number_masked
        OR a.bank_account_number_masked = b.bank_account_number_masked)),
rc AS (
  SELECT lan, count(*) AS n, count(*) FILTER (WHERE collection_mode <> 'CASH') AS non_cash
  FROM v_coll WHERE NOT is_reversed GROUP BY lan),
s AS (
  SELECT d.lan, d.customer_id, d.branch_code, d.disbursement_date, d.disbursement_amount,
         (c.customer_creation_date = d.disbursement_date AND d.disbursement_mode = 'CASH') AS s1,
         d.customer_id IN (SELECT customer_id FROM shared) AS s2,
         ((rc.n IS NULL AND d.disbursement_date + INTERVAL 75 DAY <= {{fy_end}})
           OR (rc.n > 0 AND rc.non_cash = 0)) AS s3
  FROM silver_disbursements d LEFT JOIN c ON c.customer_id = d.customer_id LEFT JOIN rc ON rc.lan = d.lan)
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, disbursement_date AS as_on_date,
       s1::INT + s2::INT + s3::INT AS actual, {{min_signs}} AS expected, disbursement_amount AS amount_at_risk,
       concat_ws('; ', CASE WHEN s1 THEN 'created same day, paid in cash' END,
                 CASE WHEN s2 THEN 'shares KYC / mobile / bank account' END,
                 CASE WHEN s3 THEN 'no receipt or only cash receipts' END) AS reason,
       CASE WHEN s1::INT + s2::INT + s3::INT = 3 THEN 'High' ELSE 'Medium' END AS severity
FROM s WHERE s1::INT + s2::INT + s3::INT >= {{min_signs}}
