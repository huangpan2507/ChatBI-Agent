WITH "eligible_study" AS (
  SELECT
    "s"."organ_code" AS "organ_code",
    "s"."link_id" AS "link_id",
    COALESCE("s"."organ_name", '') AS "hospital"
  FROM "dwd_dp_study_info" AS "s"
  WHERE
    "s"."chk_modality" = 'CT'
    AND EXISTS(
      SELECT
        1 AS "1"
      FROM "dwd_dp_report_info" AS "r"
      WHERE
        "r"."organ_code" = "s"."organ_code"
        AND "r"."link_id" = "s"."link_id"
        AND NOT "r"."rv2_dt" IS NULL
    )
), "study_metrics" AS (
  SELECT
    "es"."organ_code" AS "organ_code",
    "es"."link_id" AS "link_id",
    "es"."hospital" AS "hospital",
    COUNT("oi"."object_key") AS "object_count",
    COALESCE(SUM(CAST("oi"."object_size" AS REAL)), 0) AS "total_bytes"
  FROM "eligible_study" AS "es"
  LEFT JOIN "dwd_dp_series_info" AS "se"
    ON "se"."organ_code" = "es"."organ_code" AND "se"."link_id" = "es"."link_id"
  LEFT JOIN "dwd_dp_oss_image_info" AS "oi"
    ON "oi"."series_key" = "se"."primary_key"
  GROUP BY
    "es"."organ_code",
    "es"."link_id",
    "es"."hospital"
)
SELECT
  "sm"."organ_code" AS "organ_code",
  "sm"."hospital" AS "hospital",
  COUNT("sm"."link_id") AS "exam_count",
  SUM("sm"."object_count") AS "object_count",
  SUM("sm"."total_bytes") AS "total_bytes",
  ROUND(SUM("sm"."total_bytes") / NULLIF(COUNT("sm"."link_id"), 0), 2) AS "avg_bytes_per_exam"
FROM "study_metrics" AS "sm"
GROUP BY
  "sm"."organ_code",
  "sm"."hospital"
ORDER BY
  "avg_bytes_per_exam" DESC,
  "organ_code",
  "hospital"
LIMIT 101
