WITH refund_counts AS (
  SELECT organ_code,
    COUNT(*) AS refund_count,
    SUM(CASE
      WHEN EXISTS (
        SELECT 1
        FROM SETL_INFO
        WHERE SETL_INFO.organ_code = SETL_REFD_INFO.organ_code
          AND SETL_INFO.system_id = SETL_REFD_INFO.system_id
          AND SETL_INFO.setl_hos_id = SETL_REFD_INFO.init_setl_hos_id) THEN 1 ELSE 0 END) AS original_matched,
    SUM(CASE
      WHEN EXISTS (
        SELECT 1
        FROM SETL_INFO
        WHERE SETL_INFO.organ_code = SETL_REFD_INFO.organ_code
          AND SETL_INFO.system_id = SETL_REFD_INFO.system_id
          AND SETL_INFO.setl_hos_id = SETL_REFD_INFO.setl_hos_id) THEN 1 ELSE 0 END) AS reversal_matched
  FROM SETL_REFD_INFO
  GROUP BY organ_code)
SELECT dim_main_medical_organ_da.organ_code AS organ_code,
       dim_main_medical_organ_da.organ_name AS organ_name,
       CASE
         WHEN refund_counts.refund_count IS NULL THEN 0 ELSE refund_counts.refund_count END AS refund_count,
       CASE
         WHEN refund_counts.original_matched IS NULL THEN 0 ELSE refund_counts.original_matched END AS original_matched,
       ROUND(1.0 * refund_counts.original_matched * 100 / NULLIF(refund_counts.refund_count, 0), 2) AS original_pct,
       CASE
         WHEN refund_counts.reversal_matched IS NULL THEN 0 ELSE refund_counts.reversal_matched END AS reversal_matched,
       ROUND(1.0 * refund_counts.reversal_matched * 100 / NULLIF(refund_counts.refund_count, 0), 2) AS reversal_pct
FROM dim_main_medical_organ_da
LEFT JOIN refund_counts
  ON refund_counts.organ_code = dim_main_medical_organ_da.organ_code
ORDER BY dim_main_medical_organ_da.organ_code
