-- DBR-04 What complaints are telling us: complaint descriptions grouped as loan not taken,
-- payment not recorded, product not wanted or staff conduct, and traced to the loan, receipt
-- or product that earned a fee. Flags complaints that contradict a fee-earning record, and
-- serious complaints recorded as a query.
-- requires: complaints
-- population: SELECT count(*) FROM silver_complaints
WITH c AS (
  SELECT *, CASE
      WHEN regexp_matches(lower(complaint_description), 'loan not taken|did not take|never took|not applied|loan not availed') THEN 'loan not taken'
      WHEN regexp_matches(lower(complaint_description), 'not credited|not recorded|not updated|paid but|payment not') THEN 'payment not recorded'
      WHEN regexp_matches(lower(complaint_description), 'not wanted|without (my )?consent|forced|did not ask|insurance not') THEN 'product not wanted'
      WHEN regexp_matches(lower(complaint_description), 'harass|abus|threat|bribe|misbehav|rude') THEN 'staff conduct'
    END AS theme
  FROM silver_complaints)
SELECT register_source || '|' || complaint_id AS entity_id, 'complaint' AS entity_type, lan, customer_id,
       branch_code, employee_id, complaint_date AS as_on_date, theme AS expected, complaint_type AS actual,
       CASE WHEN theme = 'loan not taken' AND lan IN (SELECT lan FROM v_disb)
              THEN 'complaint says the loan was not taken, but the loan earns fees'
            WHEN theme = 'payment not recorded' THEN 'complaint says a payment was not recorded'
            WHEN theme = 'product not wanted' THEN 'complaint says a fee-earning product was not wanted'
            WHEN theme = 'staff conduct' THEN 'complaint about staff conduct'
       END || CASE WHEN upper(coalesce(complaint_type, '')) IN ('QUERY', 'REQUEST', 'SERVICE') THEN '; recorded as ' || complaint_type ELSE '' END AS reason,
       CASE WHEN theme IN ('loan not taken', 'payment not recorded') THEN 'High' ELSE 'Medium' END AS severity,
       _row_no AS source_row_no
FROM c WHERE theme IS NOT NULL
