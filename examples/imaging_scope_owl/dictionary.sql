-- 集中维护的 SQL。键和列来自与 OWL 组相同的第二讲投影。
WITH refunded AS (
  SELECT DISTINCT a.requestsStudy_key AS study
  FROM Refund r JOIN FeeLine f ON f.billedOn_key = r.reversal_key
  JOIN Application a ON a.key = f.forApplication_key
), reviewed AS (
  SELECT DISTINCT reportsStudy_key AS study FROM Report
  WHERE secondReviewTime IS NOT NULL AND secondReviewTime <> ''
), scope AS (
  SELECT study FROM refunded UNION SELECT study FROM reviewed
), priority AS (
  SELECT study FROM refunded INTERSECT SELECT study FROM reviewed
), materials AS (
  SELECT reportsStudy_key AS study, 'Report/' || key AS item FROM Report
  /* storage */
)
SELECT DISTINCT m.study, m.item, p.study IS NOT NULL AS priority
FROM materials m JOIN scope USING(study) LEFT JOIN priority p USING(study)
ORDER BY m.study, m.item
