WITH eligible_studies AS (
  SELECT s.organ_code,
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
), study_stats AS (
  SELECT e.organ_code,
         e.organ_name,
         e.link_id,
         e.chk_modality,
         COUNT(i.object_key) AS object_count,
         COALESCE(SUM(i.object_size), 0) AS total_bytes
  FROM eligible_studies AS e
  LEFT JOIN dwd_dp_series_info AS se
    ON se.organ_code = e.organ_code
   AND se.link_id = e.link_id
  LEFT JOIN dwd_dp_oss_image_info AS i
    ON i.series_key = se.primary_key
  GROUP BY e.organ_code, e.organ_name, e.link_id, e.chk_modality
), modality_stats AS (
  SELECT chk_modality,
         SUM(total_bytes) AS total_bytes
  FROM study_stats
  GROUP BY chk_modality
), top_modalities AS (
  SELECT chk_modality
  FROM (
    SELECT chk_modality,
           RANK() OVER (ORDER BY total_bytes DESC) AS modality_rank
    FROM modality_stats
  )
  WHERE modality_rank = 1
), hospital_stats AS (
  SELECT ss.chk_modality,
         ss.organ_code,
         ss.organ_name,
         COUNT(*) AS study_count,
         SUM(ss.object_count) AS object_count,
         SUM(ss.total_bytes) AS total_bytes,
         ROUND(1.0 * SUM(ss.total_bytes) / COUNT(*), 2) AS avg_bytes_per_study
  FROM study_stats AS ss
  INNER JOIN top_modalities AS tm
    ON tm.chk_modality IS ss.chk_modality
  GROUP BY ss.chk_modality, ss.organ_code, ss.organ_name
), ranked AS (
  SELECT *,
         RANK() OVER (
           PARTITION BY chk_modality
           ORDER BY avg_bytes_per_study DESC
         ) AS hospital_rank
  FROM hospital_stats
)
SELECT chk_modality AS "模态",
       organ_code AS "医院代码",
       organ_name AS "医院名称",
       study_count AS "检查数",
       object_count AS "对象数",
       total_bytes AS "总字节",
       avg_bytes_per_study AS "每次平均字节",
       hospital_rank AS "医院排名"
FROM ranked
ORDER BY chk_modality, hospital_rank, organ_code, organ_name;
