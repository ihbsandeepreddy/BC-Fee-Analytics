-- FSB-11 Complaints hidden from the Bank and regulator: serious complaints (loan not taken,
-- payment not credited, insurance not wanted, harsh recovery) in the Bank's register but not
-- in BFIL's, and serious complaints closed as not upheld within 7 days.
-- requires: complaints
-- population: SELECT count(*) FROM silver_complaints
-- param match_days = 7
WITH c AS (
  SELECT * FROM silver_complaints
  WHERE regexp_matches(lower(complaint_description),
        'loan not taken|did not take|never took|not credited|paid but|insurance not|not wanted|harass|threat|abus|force')),
f AS (SELECT * FROM silver_complaints WHERE register_source = 'BFIL')
SELECT c.register_source || '|' || c.complaint_id AS entity_id, 'complaint' AS entity_type, c.lan, c.customer_id,
       c.branch_code, c.employee_id, c.complaint_date AS as_on_date, c.complaint_description AS actual,
       CASE WHEN c.register_source = 'BANK' THEN 'serious complaint held by the Bank, missing from BFIL''s register'
            ELSE 'serious complaint closed as not upheld within 7 days' END AS reason,
       'High' AS severity
FROM c
WHERE (c.register_source = 'BANK' AND NOT EXISTS (
         SELECT 1 FROM f WHERE f.customer_id IS NOT DISTINCT FROM c.customer_id
           AND abs(date_diff('day', f.complaint_date, c.complaint_date)) <= {{match_days}}))
   OR (c.register_source = 'BFIL' AND NOT coalesce(c.upheld_flag, FALSE)
       AND date_diff('day', c.complaint_date, c.complaint_closure_date) <= 7)
