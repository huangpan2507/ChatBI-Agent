WITH hospitals AS (
    SELECT organ_code, MIN(organ_name) AS organ_name
    FROM main.dim_main_medical_organ_da
    GROUP BY organ_code
),
refund_stats AS (
    SELECT
        r.organ_code,
        COUNT(*) AS refund_count,
        SUM(EXISTS (
            SELECT 1
            FROM main.SETL_INFO AS s
            WHERE s.organ_code = r.organ_code
              AND s.system_id = r.system_id
              AND s.setl_hos_id = r.init_setl_hos_id
        )) AS original_count,
        SUM(EXISTS (
            SELECT 1
            FROM main.SETL_INFO AS s
            WHERE s.organ_code = r.organ_code
              AND s.system_id = r.system_id
              AND s.setl_hos_id = r.setl_hos_id
        )) AS reversal_count
    FROM main.SETL_REFD_INFO AS r
    GROUP BY r.organ_code
)
SELECT
    h.organ_code,
    h.organ_name,
    COALESCE(t.refund_count, 0) AS refund_count,
    COALESCE(t.original_count, 0) AS original_count,
    COALESCE(t.reversal_count, 0) AS reversal_count,
    ROUND(100.0 * t.original_count / NULLIF(t.refund_count, 0), 2) AS original_pct,
    ROUND(100.0 * t.reversal_count / NULLIF(t.refund_count, 0), 2) AS reversal_pct
FROM hospitals AS h
LEFT JOIN refund_stats AS t ON t.organ_code = h.organ_code
ORDER BY h.organ_code ASC
