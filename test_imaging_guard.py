"""把通过校验的 SQL 交给内存 SQLite，验证占位符和结果字段的实际行为。"""
import sqlite3
import unittest
from contextlib import closing

from chatbi_demo_agent.imaging_guard import checked_sql


TABLES = {
    "Hospital": ["code", "name"],
    "refund": ["code", "sid", "original", "reversal"],
    "visible": ["code", "bill"],
}


class ImagingGuardTests(unittest.TestCase):
    def test_evidence_does_not_convert_amounts(self):
        for sql in ("SELECT ROUND(bill/100.0, 2) AS amount_yuan FROM visible",
                    "WITH x AS (SELECT bill/100 AS y FROM visible) SELECT y AS amount_yuan FROM x"):
            with self.assertRaisesRegex(ValueError, "不得换算"):
                checked_sql(sql, tables=TABLES, output=["amount_yuan"], params={}, preserve_rows=True)

    def test_evidence_must_retain_duplicate_source_rows(self):
        with self.assertRaisesRegex(ValueError, "保留重复行"):
            checked_sql("WITH x AS (SELECT DISTINCT bill FROM visible) SELECT bill FROM x",
                        tables=TABLES, output=["bill"], params={}, preserve_rows=True)

    def execute(self, sql, output, **params):
        text = checked_sql(sql, tables=TABLES, output=output, params=params)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""
                CREATE TABLE Hospital(code, name, secret);
                INSERT INTO Hospital VALUES ('A','明澜医院', 'private'), ('B','其他医院', NULL);
                CREATE TABLE refund(code, sid, original, reversal);
                INSERT INTO refund VALUES ('A','1','10','20'), ('A','1','11','21');
                CREATE TABLE visible(code, bill);
                INSERT INTO visible VALUES ('A','20'), ('A','20');
            """)
            return db.execute(text).fetchall()

    def test_cte_dedup_and_rate(self):
        rows = self.execute("""
            WITH v AS (SELECT DISTINCT code, bill FROM visible)
            SELECT h.name, COUNT(r.code) AS n,
                   ROUND(100.0 * SUM(CASE WHEN v.bill IS NOT NULL THEN 1 ELSE 0 END)
                       / NULLIF(COUNT(r.code), 0), 2) AS pct
            FROM Hospital h JOIN refund r ON r.code=h.code
            LEFT JOIN v ON v.code=r.code AND v.bill=r.reversal
            WHERE INSTR(h.name, :hospital) > 0 GROUP BY h.name HAVING n>0 ORDER BY pct
        """, ["n", "name", "pct"], hospital="明澜")
        self.assertEqual(rows, [("明澜医院", 2, 50.0)])

    def test_exists_and_window_functions(self):
        rows = self.execute("""
            SELECT r.reversal, COUNT(*) OVER () AS n,
                   ROW_NUMBER() OVER (PARTITION BY r.code ORDER BY r.reversal) AS rn
            FROM refund r WHERE NOT EXISTS (
                SELECT 1 FROM visible v WHERE v.code=r.code AND v.bill=r.reversal
            )
        """, ["reversal", "n", "rn"])
        self.assertEqual(rows, [("21", 1, 1)])

    def test_all_evidence_bindings(self):
        rows = self.execute("""
            SELECT r.reversal FROM refund r JOIN Hospital h ON h.code=r.code AND h.code=:organ_code
            WHERE r.sid=:system_id AND r.original=:original_id AND r.reversal=:reversal_id
        """, ["reversal"], organ_code="A", system_id="1", original_id="11", reversal_id="21")
        self.assertEqual(rows, [("21",)])

    def test_invalid_query_is_never_executed(self):
        for query in (
            "", "SELECT FROM", "PRAGMA database_list", "DELETE FROM refund",
            "SELECT name FROM Hospital; DELETE FROM refund",
            "WITH RECURSIVE t AS (SELECT name FROM Hospital) SELECT name FROM t",
            "WITH Hospital AS (SELECT name FROM Hospital) SELECT name FROM Hospital",
            "SELECT readfile(name) AS name FROM Hospital", "SELECT load_extension(name) AS name FROM Hospital",
            "SELECT name FROM sqlite_master", "SELECT name FROM main.Hospital",
            "SELECT secret AS name FROM Hospital", "SELECT h.secret AS name FROM Hospital h",
            "SELECT name FROM Hospital GROUP BY name HAVING secret > 0",
            "SELECT h.name FROM Hospital h WHERE EXISTS (SELECT 1 FROM refund r WHERE r.name=h.name)",
            "WITH t AS (SELECT name FROM Hospital) SELECT t.code AS name FROM t",
            "SELECT * FROM Hospital", "SELECT name AS wrong FROM Hospital",
            "SELECT name, name FROM Hospital", "SELECT name, code FROM Hospital",
            "SELECT 1 AS name FROM Hospital", "SELECT 85.71 AS name FROM Hospital",
            "WITH t AS (SELECT 1 AS name FROM Hospital) SELECT name FROM t",
            "SELECT name FROM Hospital WHERE name='明澜医院'",
            "SELECT name FROM Hospital UNION ALL SELECT name FROM Hospital",
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                checked_sql(query, tables=TABLES, output=["name"], params={})

    def test_parameters_must_restrict_rows(self):
        for query in (
            "SELECT name FROM Hospital", "SELECT name FROM Hospital WHERE name=:other",
            "SELECT name FROM Hospital WHERE name=?",
            "SELECT name FROM Hospital WHERE :hospital=:hospital",
            "SELECT name FROM Hospital WHERE code>:hospital",
            "SELECT name FROM Hospital WHERE name IN (:hospital,name)",
            "SELECT name FROM Hospital WHERE name=:hospital OR 1=1",
            "SELECT name FROM Hospital WHERE name=:hospital AND code=:organ_code",
            "WITH x AS (SELECT name FROM Hospital WHERE name=:hospital) SELECT name FROM Hospital",
        ):
            with self.subTest(query=query), self.assertRaises(ValueError):
                checked_sql(query, tables=TABLES, output=["name"], params={"hospital": "甲医院"})
        with self.assertRaises(ValueError):
            checked_sql("SELECT name FROM Hospital WHERE name=:hospital", tables=TABLES, output=["name"],
                        params={"hospital": "x' OR 1=1 --"})
        with self.assertRaises(ValueError):
            checked_sql("SELECT name FROM Hospital WHERE name=:other", tables=TABLES, output=["name"],
                        params={"other": "甲医院"})
