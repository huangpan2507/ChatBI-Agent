"""离线迁移测试。真实目标另由 migrate verify 读回整库校验。"""
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from decimal import Decimal
from unittest.mock import Mock

from .migrate import DEFAULT_SOURCE, constraints, copy, ddl, digest, inventory, names, q, source


class SafetyTests(unittest.TestCase):
    def test_existing_target_rejected_before_any_inserts(self):
        cursor = Mock()
        cursor.execute.side_effect = RuntimeError("database already exists")
        with self.assertRaisesRegex(RuntimeError, "already exists"):
            copy(None, cursor, {}, ({}, [], {}))
        cursor.execute.assert_called_once()
        self.assertRegex(cursor.execute.call_args.args[0], "^CREATE DATABASE `")
        cursor.executemany.assert_not_called()

    def test_value_equivalence_preserves_multiplicity_precision_and_null(self):
        cols = [{"type": "DECIMAL(18,4)"}, {"type": "DATETIME(3)"}, {"type": "TEXT"}]
        row = (0.1, "2026-06-01 00:00:00.000", None)
        typed = (Decimal("0.1000"), datetime(2026, 6, 1), None)
        self.assertEqual(digest([row], cols), digest([typed], cols))
        self.assertNotEqual(digest([row], cols), digest([row, row], cols))
        for changed in ((0.11, row[1], None), (0.1, row[1], ""), (0.1, "2026-06-01 00:00:00.001", None)):
            self.assertNotEqual(digest([row], cols), digest([changed], cols))
        large = [{"type": "DECIMAL(38,2)"}]
        self.assertNotEqual(digest([(10**33,)], large), digest([(10**33 + 1,)], large))


@unittest.skipUnless(DEFAULT_SOURCE.is_file(), "需要修正版医保影像云教学库")
class SnapshotTests(unittest.TestCase):
    def test_complete_key_and_view_plan(self):
        with closing(source()) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("CREATE TABLE test_probe (id INT)")
            objects = inventory(db)
            tables, keys, views = ddl(objects)
            self.assertEqual((len(tables), len(views), len(keys)), (10, 6, 51))
            self.assertEqual(sum(len(objects[t]["columns"]) for t in tables), 768)
            self.assertEqual(sum(len(objects[t]["foreign_keys"]) for t in tables), 21)
            self.assertEqual(sum(len(objects[t]["unique"]) for t in tables), 13)
            self.assertEqual(sum(k.startswith("pk_ref") for _, k, _ in constraints(objects)), 7)
            for name, create in tables.items():
                self.assertIn(f"UNIQUE KEY ({names(objects[name]['primary_key'])})", create)

            # 在独立内存副本运行翻译后的六个视图，和原库全量比较。
            with closing(sqlite3.connect(":memory:")) as mirror:
                db.backup(mirror)
                mirror.create_function("GREATEST", 2, max)
                for name, create in views.items():
                    mirror.execute(f"DROP VIEW {q(name)}")
                    mirror.execute(create)
                    select = f"SELECT * FROM {q(name)}"
                    self.assertCountEqual(db.execute(select).fetchall(), mirror.execute(select).fetchall())


if __name__ == "__main__":
    unittest.main()
