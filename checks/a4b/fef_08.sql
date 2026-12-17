-- FEF-08 Refunds that never reach the customer: charge refunds and cancelled policies matched
-- to complaints of 'refund not received' or 'insurance money not returned'.
-- requires: complaints
-- population: SELECT count(*) FROM silver_complaints
WITH c AS (
  SELECT * FROM silver_complaints
  WHERE regexp_matches(lower(complaint_description), 'refund|money not returned|premium not returned|not returned')),
m AS (
  SELECT c.register_source || '|' || c.complaint_id AS entity_id, c.lan, c.employee_id, c.branch_code, c.complaint_date,
         (SELECT sum(refund_amount) FROM silver_charges g WHERE g.lan = c.lan AND g.refund_amount > 0) AS refunds,
         (SELECT count(*) FROM silver_insurance i WHERE i.lan = c.lan AND i.policy_cancellation_date IS NOT NULL) AS cancelled
  FROM c)
SELECT entity_id, 'complaint' AS entity_type, lan, employee_id, branch_code, complaint_date AS as_on_date,
       refunds AS amount_at_risk,
       CASE WHEN cancelled > 0 THEN 'complaint of insurance money not returned on a cancelled policy'
            ELSE 'complaint of a refund not received on a refunded charge' END AS reason,
       'High' AS severity
FROM m WHERE cancelled > 0 OR refunds > 0
