WITH eligible_studies AS (
  SELECT
    s.organ_code,
    s.organ_name,
    s.link_id,
    s.chk_modality
  FROM dwd_dp_study_info AS s
  WHERE EXISTS (
    SELECT 1
    FROM dwd_dp_report_info AS r
    WHERE r.organ_code = s.organ_code
      AND r.link_id = s.link_id
      AND r.rv2_dt IS NOT NULL
  )
), study_storage AS (
  SELECT
    es.organ_code,
    es.link_id,
    COUNT(i.object_key) AS object_count,
    COALESCE(SUM(i.object_size), 0) AS total_bytes
  FROM eligible_studies AS es
  LEFT JOIN dwd_dp_series_info AS se
    ON se.organ_code = es.organ_code
   AND se.link_id = es.link_id
  LEFT JOIN dwd_dp_oss_image_info AS i
    ON i.series_key = se.primary_key
  GROUP BY es.organ_code, es.link_id
), modality_totals AS (
  SELECT
    es.chk_modality AS modality,
    SUM(ss.total_bytes) AS total_bytes
  FROM eligible_studies AS es
  JOIN study_storage AS ss
    ON ss.organ_code = es.organ_code
   AND ss.link_id = es.link_id
  GROUP BY es.chk_modality
), top_modalities AS (
  SELECT modality
  FROM (
    SELECT
      modality,
      DENSE_RANK() OVER (ORDER BY total_bytes DESC) AS byte_rank
    FROM modality_totals
  )
  WHERE byte_rank = 1
), hospital_stats AS (
  SELECT
    es.chk_modality AS modality,
    es.organ_code,
    es.organ_name,
    COUNT(*) AS study_count,
    SUM(ss.object_count) AS object_count,
    SUM(ss.total_bytes) AS total_bytes,
    1.0 * SUM(ss.total_bytes) / COUNT(*) AS avg_bytes_raw
  FROM eligible_studies AS es
  JOIN top_modalities AS tm
    ON tm.modality IS es.chk_modality
  JOIN study_storage AS ss
    ON ss.organ_code = es.organ_code
   AND ss.link_id = es.link_id
  GROUP BY es.chk_modality, es.organ_code, es.organ_name
), ranked AS (
  SELECT
    modality,
    organ_code,
    organ_name,
    study_count,
    object_count,
    total_bytes,
    avg_bytes_raw,
    DENSE_RANK() OVER (
      PARTITION BY modality
      ORDER BY avg_bytes_raw DESC
    ) AS avg_byte_rank
  FROM hospital_stats
)
SELECT
  modality AS "第一名模态",
  organ_code AS "医院代码",
  organ_name AS "医院名称",
  study_count AS "检查数",
  object_count AS "对象数",
  total_bytes AS "总字节",
  ROUND(avg_bytes_raw, 2) AS "每次平均字节",
  avg_byte_rank AS "平均字节排名",
  CASE WHEN avg_byte_rank = 1 THEN 1 ELSE 0 END AS "是否第一"
FROM ranked
ORDER BY modality, avg_byte_rank, organ_code, organ_name;
