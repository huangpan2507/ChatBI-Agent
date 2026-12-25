WITH "series_by_study" AS (
  SELECT
    "sr"."organ_code" AS "organ_code",
    "sr"."link_id" AS "link_id",
    COUNT("sr"."primary_key") AS "series_count"
  FROM "dwd_dp_series_info" AS "sr"
  GROUP BY
    "sr"."organ_code",
    "sr"."link_id"
)
SELECT
  "s"."chk_modality" AS "modality",
  COUNT("s"."link_id") AS "examination_count",
  COALESCE(SUM("sb"."series_count"), 0) AS "series_count",
  ROUND(
    CAST(COALESCE(SUM("sb"."series_count"), 0) AS REAL) / NULLIF(COUNT("s"."link_id"), 0),
    2
  ) AS "average_series_per_examination"
FROM "dwd_dp_study_info" AS "s"
LEFT JOIN "series_by_study" AS "sb"
  ON "sb"."organ_code" = "s"."organ_code" AND "sb"."link_id" = "s"."link_id"
GROUP BY
  "s"."chk_modality"
LIMIT 101
