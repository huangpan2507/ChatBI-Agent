WITH refunds AS (
  SELECT ROW_NUMBER() OVER () AS refund_no,
         r.organ_code, r.system_id,
         r.init_setl_hos_id AS original_id, r.setl_hos_id AS reversal_id,
         EXISTS (
           SELECT 1
           FROM SETL_INFO s
           WHERE s.organ_code = r.organ_code
             AND s.system_id = r.system_id
             AND s.setl_hos_id = r.setl_hos_id
         ) AS matched
  FROM SETL_REFD_INFO r
  WHERE r.organ_code IN (
    SELECT organ_code
    FROM dim_main_medical_organ_da
    WHERE organ_name = '常州明澜医院'
  )
),
totals AS (
  SELECT CASE WHEN COUNT(DISTINCT organ_code) = 1 THEN MIN(organ_code) END AS organ_code,
         CASE WHEN COUNT(DISTINCT system_id) = 1 THEN MIN(system_id) END AS system_id,
         COUNT(*) AS refund_count, COALESCE(SUM(matched), 0) AS matched_count,
         ROUND(100.0 * AVG(matched), 2) AS pct
  FROM refunds
),
candidates AS (
  SELECT r.organ_code, r.system_id, r.original_id, r.reversal_id,
         s.rpt_no, d.link_id, d.proj_name,
         ROW_NUMBER() OVER (
           PARTITION BY r.refund_no, d.link_id, CASE WHEN d.link_id IS NULL THEN s.rpt_no END
           ORDER BY s.rpt_no, d.proj_name
         ) AS rn
  FROM refunds r
  LEFT JOIN SETL_INFO s
    ON s.organ_code = r.organ_code AND s.system_id = r.system_id
   AND s.setl_hos_id = r.original_id
  LEFT JOIN EMR_INSPECTION_DOCUMENT_RECORD d
    ON d.organ_code = s.organ_code AND d.rpt_no = s.rpt_no
  WHERE r.matched = 0
)
SELECT COALESCE(c.organ_code, t.organ_code) AS organ_code,
       COALESCE(c.system_id, t.system_id) AS system_id,
       t.refund_count, t.matched_count, t.pct,
       c.original_id, c.reversal_id, c.rpt_no, c.link_id, c.proj_name
FROM totals t
LEFT JOIN candidates c ON c.rn = 1
ORDER BY c.reversal_id, c.link_id
