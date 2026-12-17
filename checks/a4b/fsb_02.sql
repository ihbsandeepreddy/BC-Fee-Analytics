-- FSB-02 Loans without consent. Signs per loan: no first instalment paid (45 days after
-- disbursement), paid out in cash, customer created the same day. Flags loans with 2 or more
-- signs (month-end disbursement is shown as a further sign), and any complaint of 'loan not
-- taken' on a disbursed loan. Month-end bursts by branch are DBR-02.
-- requires: disbursements, customer_master
-- population: SELECT count(*) FROM silver_disbursements
-- param min_signs = 2
WITH s AS (
  SELECT d.lan, d.customer_id, d.branch_code, d.disbursement_date, d.disbursement_amount,
         (NOT EXISTS (SELECT 1 FROM v_coll c WHERE c.lan = d.lan AND NOT c.is_reversed
                      AND c.receipt_date <= d.disbursement_date + INTERVAL 45 DAY)
          AND d.disbursement_date + INTERVAL 45 DAY <= {{fy_end}}) AS no_first,
         d.disbursement_mode = 'CASH' AS cash,
         cu.customer_creation_date = d.disbursement_date AS same_day,
         day(d.disbursement_date) > day(last_day(d.disbursement_date)) - 3 AS month_end
  FROM silver_disbursements d LEFT JOIN v_customer cu USING (customer_id)
  WHERE d.disbursement_date >= {{fy_start}}),
signs AS (
  SELECT *, coalesce(no_first, FALSE)::INT + coalesce(cash, FALSE)::INT + coalesce(same_day, FALSE)::INT
            AS n FROM s),
comp AS (
  SELECT c.register_source || '|' || c.complaint_id AS entity_id, c.lan, c.customer_id, c.branch_code,
         c.complaint_date
  FROM silver_complaints c
  WHERE regexp_matches(lower(c.complaint_description), 'loan not taken|did not take|never took|not applied|loan not availed')
    AND c.lan IN (SELECT lan FROM silver_disbursements))
SELECT lan AS entity_id, 'lan' AS entity_type, lan, customer_id, branch_code, disbursement_date AS as_on_date,
       n AS actual, disbursement_amount AS amount_at_risk,
       concat_ws('; ', CASE WHEN no_first THEN 'no first instalment' END, CASE WHEN cash THEN 'paid in cash' END,
                 CASE WHEN same_day THEN 'customer created the same day' END,
                 CASE WHEN month_end THEN 'month-end disbursement' END) AS reason,
       CASE WHEN n >= 3 THEN 'High' ELSE 'Medium' END AS severity
FROM signs WHERE n >= {{min_signs}}
UNION ALL
SELECT entity_id, 'complaint', lan, customer_id, branch_code, complaint_date, NULL, NULL,
       'complaint of loan not taken on a disbursed loan', 'High'
FROM comp
