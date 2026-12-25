WITH "eligible_study" AS (
  SELECT
    "s"."organ_code" AS "organ_code",
    "s"."organ_name" AS "organ_name",
    "s"."link_id" AS "link_id"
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
        AND "r"."rv2_dt" <> ''
    )
), "study_usage" AS (
  SELECT
    "e"."organ_code" AS "organ_code",
    "e"."organ_name" AS "organ_name",
    "e"."link_id" AS "link_id",
    COUNT("i"."object_key") AS "object_count",
    COALESCE(SUM("i"."object_size"), 0) AS "total_bytes"
  FROM "eligible_study" AS "e"
  LEFT JOIN "dwd_dp_series_info" AS "se"
    ON "se"."organ_code" = "e"."organ_code" AND "se"."link_id" = "e"."link_id"
  LEFT JOIN "dwd_dp_oss_image_info" AS "i"
    ON "i"."series_key" = "se"."primary_key"
  GROUP BY
    "e"."organ_code",
    "e"."organ_name",
    "e"."link_id"
)
SELECT
  "study_usage"."organ_code" AS "organ_code",
  "study_usage"."organ_name" AS "hospital_name",
  COUNT("study_usage"."link_id") AS "study_count",
  SUM("study_usage"."object_count") AS "object_count",
  SUM("study_usage"."total_bytes") AS "total_bytes",
  ROUND(
    1.0 * SUM("study_usage"."total_bytes") / NULLIF(COUNT("study_usage"."link_id"), 0),
    2
  ) AS "avg_bytes_per_study"
FROM "study_usage" AS "study_usage"
GROUP BY
  "study_usage"."organ_code",
  "study_usage"."organ_name"
ORDER BY
  "avg_bytes_per_study" DESC,
  "organ_code",
  "hospital_name"
LIMIT 101
