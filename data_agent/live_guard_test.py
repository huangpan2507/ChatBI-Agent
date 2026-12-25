"""使用发布包中的真实 Doris 投影，验证模型查询的边界。"""
import json
import unittest
from pathlib import Path

import sqlglot

from .live_guard import allowed_fields, compile_sql

PROJECTIONS = json.loads((Path(__file__).parents[1] / "examples/data_agent/release/projections.json").read_text())


class LiveGuardTests(unittest.TestCase):
    def test_only_referenced_ctes_and_approved_fields(self):
        fields = allowed_fields(PROJECTIONS)
        self.assertEqual(len(fields), 11)
        self.assertNotIn("applyingDoctorCode", fields["Application"])
        self.assertNotIn("visitNumber", fields["Visit"])
        sql = compile_sql("""
            WITH totals AS (
              SELECT s.modality, COUNT(DISTINCT s.key) AS n, SUM(s.imageTotal) AS c
              FROM Study s JOIN Application a ON a.requestsStudy_key=s.key GROUP BY s.modality
            )
            SELECT t.modality AS 模态, ROUND(t.c / NULLIF(t.n, 0), 2) AS 平均张数,
                   DENSE_RANK() OVER (ORDER BY t.c DESC) AS 排名
            FROM totals t ORDER BY 平均张数 DESC LIMIT 200
        """, PROJECTIONS)
        result = sqlglot.parse_one(sql, read="doris")
        self.assertEqual(result.named_selects, ["模态", "平均张数", "排名"])
        self.assertEqual([c.alias for c in result.ctes], ["Application", "Study", "totals"])
        self.assertNotIn("app_doc_med_no", sql)
        self.assertTrue(sql.endswith("LIMIT 100"))

    def test_hospital_path_and_union(self):
        sql = compile_sql("""
            SELECT h.hospitalName AS 医院, COUNT(DISTINCT p.key) AS 人数
            FROM Hospital h JOIN Patient p ON h.key=p.registeredAt_key
            JOIN Visit v ON v.forPatient_key=p.key
            WHERE h.hospitalName LIKE '%明澜%' GROUP BY h.hospitalName
            UNION ALL
            SELECT '合计', COUNT(*) FROM (SELECT DISTINCT hospitalName FROM Hospital) x
            LIMIT 5
        """, PROJECTIONS)
        self.assertIn("UNION ALL", sql)
        self.assertTrue(sql.endswith("LIMIT 5"))

    def test_subquery_and_join_preserve_aliases(self):
        sql = compile_sql("""
            SELECT r.key AS r_key, o.totalFen AS o_totalFen, n.feeItem AS n_feeItem
            FROM Refund r JOIN Settlement o ON o.key=r.original_key
            JOIN FeeLine n ON n.billedOn_key=r.reversal_key
            WHERE EXISTS (SELECT 1 FROM Application a WHERE a.key=n.forApplication_key)
        """, PROJECTIONS, limit=8)
        self.assertTrue(sql.endswith("LIMIT 8"))
        self.assertEqual(sqlglot.parse_one(sql, read="doris").named_selects, ["r_key", "o_totalFen", "n_feeItem"])

    def test_reject_queries(self):
        for sql in (
            "DELETE FROM Study", "SELECT modality FROM Study; SELECT modality FROM Study",
            "SELECT * FROM Study", "SELECT 33 AS n FROM Study",
            "SELECT COUNT(*) FROM imaging_cloud.Study", "SELECT COUNT(*) FROM dwd_dp_study_info",
            "WITH Study AS (SELECT hospitalName FROM Hospital) SELECT hospitalName FROM Study",
            "WITH x AS (SELECT modality FROM Study) SELECT * FROM x",
            "WITH RECURSIVE x AS (SELECT modality FROM Study) SELECT modality FROM x",
            "SELECT modality FROM Study UNION ALL SELECT table_name FROM information_schema.tables",
            "SELECT SLEEP(99) FROM Study", "SELECT COUNT(*) FROM numbers('number'='30')",
            "SELECT missing FROM Study", "SELECT modality FROM Study HAVING bad=1",
            "SELECT applyingDoctorCode FROM Application", "SELECT reportingDoctorCode FROM Report",
            "SELECT p.key AS code FROM Patient p", "SELECT CONCAT(v.forPatient_key,'') FROM Visit v",
            "WITH c AS (SELECT p.key AS code FROM Patient p) SELECT code FROM c",
            "SELECT COUNT(*) FROM Patient p WHERE p.key LIKE 'a%'",
            "SELECT a.modality AS name, a.imageTotal AS name FROM Study a",
        ):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                compile_sql(sql, PROJECTIONS)
