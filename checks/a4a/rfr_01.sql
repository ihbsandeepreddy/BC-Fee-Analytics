-- RFR-01 Loan book roll-forward by product and month (book not written off): opening POS +
-- disbursements - principal collected (net of reversals) - write-offs and transfers =
-- expected closing POS, compared with the actual closing POS.
-- requires: portfolio, collections, loan_events
-- population: SELECT count(*) FROM (SELECT DISTINCT month, product_type FROM v_portfolio)
-- param tolerance_pct = 0.1
WITH book AS (
  SELECT month, lan, coalesce(product_type, 'OTHER') AS product_type, closing_pos
  FROM v_portfolio WHERE NOT coalesce(write_off_flag, FALSE)),
close AS (SELECT month, product_type, sum(closing_pos) AS pos FROM book GROUP BY ALL),
prod AS (SELECT lan, any_value(product_type ORDER BY month DESC) AS product_type FROM book GROUP BY lan),
disb AS (
  SELECT d.tranche AS month, coalesce(p.product_type, d.product_type, 'OTHER') AS product_type,
         sum(d.disbursement_amount) AS amt
  FROM v_disb d LEFT JOIN prod p USING (lan) GROUP BY ALL),
coll AS (
  SELECT c.month, p.product_type, sum(c.principal_collected) AS amt
  FROM v_coll c JOIN prod p USING (lan)
  WHERE NOT c.is_reversed AND NOT coalesce(c.write_off_flag, FALSE) GROUP BY ALL),
ev AS (
  SELECT e.month, p.product_type, sum(e.event_amount) AS amt
  FROM v_events e JOIN prod p USING (lan)
  WHERE e.event_type IN ('WRITE_OFF', 'TRANSFER') GROUP BY ALL),
rf AS (
  SELECT m.month, c.product_type, o.pos AS opening, coalesce(d.amt, 0) AS disbursed,
         coalesce(k.amt, 0) AS collected, coalesce(e.amt, 0) AS written_off, c.pos AS closing,
         o.pos + coalesce(d.amt, 0) - coalesce(k.amt, 0) - coalesce(e.amt, 0) AS expected
  FROM v_months m JOIN close c ON c.month = m.month
  JOIN close o ON o.month = m.prev_month AND o.product_type = c.product_type
  LEFT JOIN disb d ON d.month = m.month AND d.product_type = c.product_type
  LEFT JOIN coll k ON k.month = m.month AND k.product_type = c.product_type
  LEFT JOIN ev e ON e.month = m.month AND e.product_type = c.product_type)
SELECT product_type || '|' || CAST(month AS VARCHAR) AS entity_id, 'segment' AS entity_type,
       month AS as_on_date, opening, disbursed, collected, written_off,
       round(expected, 2) AS expected, closing AS actual, round(closing - expected, 2) AS difference,
       abs(round(closing - expected, 2)) AS amount_at_risk,
       CASE WHEN closing > expected THEN 'closing POS above the roll-forward: loans added without a disbursement'
            ELSE 'closing POS below the roll-forward: loans left without a receipt or event' END AS reason,
       CASE WHEN closing > expected THEN 'High' ELSE 'Medium' END AS severity
FROM rf
WHERE abs(closing - expected) > closing * {{tolerance_pct}} / 100
