-- CRC-03 BFIL vs Bank complaints registers: complaints the Bank holds that BFIL's register
-- does not (matched on customer, LAN and a complaint date within 7 days).
-- requires: complaints
-- population: SELECT count(*) FROM silver_complaints WHERE register_source = 'BANK'
-- param match_days = 7
WITH b AS (SELECT * FROM silver_complaints WHERE register_source = 'BANK'),
f AS (SELECT * FROM silver_complaints WHERE register_source = 'BFIL')
SELECT 'BANK|' || b.complaint_id AS entity_id, 'complaint' AS entity_type, b.customer_id, b.lan,
       b.branch_code, b.complaint_date AS as_on_date, b.complaint_type, b.complaint_description,
       b.employee_id, 'Bank complaint not in BFIL register' AS reason,
       'High' AS severity, b._row_no AS source_row_no
FROM b
WHERE NOT EXISTS (
  SELECT 1 FROM f
  WHERE f.customer_id IS NOT DISTINCT FROM b.customer_id
    AND (f.lan IS NOT DISTINCT FROM b.lan OR f.lan IS NULL OR b.lan IS NULL)
    AND abs(date_diff('day', f.complaint_date, b.complaint_date)) <= {{match_days}})
