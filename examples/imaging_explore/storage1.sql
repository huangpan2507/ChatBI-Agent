WITH "eligible_study" AS (
  SELECT
    "s"."organ_code" AS "organ_code",
    "s"."link_id" AS "link_id",
    "s"."chk_modality" AS "chk_modality"
  FROM "dwd_dp_study_info" AS "s"
  WHERE
    EXISTS(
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
    "e"."link_id" AS "link_id",
    "e"."chk_modality" AS "chk_modality",
    COUNT("i"."object_key") AS "object_count",
    COALESCE(SUM("i"."object_size"), 0) AS "total_bytes"
  FROM "eligible_study" AS "e"
  LEFT JOIN "dwd_dp_series_info" AS "se"
    ON "se"."organ_code" = "e"."organ_code" AND "se"."link_id" = "e"."link_id"
  LEFT JOIN "dwd_dp_oss_image_info" AS "i"
    ON "i"."series_key" = "se"."primary_key"
  GROUP BY
    "e"."organ_code",
    "e"."link_id",
    "e"."chk_modality"
)
SELECT
  "study_usage"."chk_modality" AS "modality",
  COUNT("study_usage"."link_id") AS "study_count",
  SUM("study_usage"."object_count") AS "object_count",
  SUM("study_usage"."total_bytes") AS "total_bytes",
  ROUND(
    1.0 * SUM("study_usage"."total_bytes") / NULLIF(COUNT("study_usage"."link_id"), 0),
    2
  ) AS "avg_bytes_per_study"
FROM "study_usage" AS "study_usage"
GROUP BY
  "study_usage"."chk_modality"
ORDER BY
  "total_bytes" DESC,
  "modality"
LIMIT 101
