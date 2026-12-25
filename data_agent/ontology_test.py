"""小样本验证保护与审核分支。全库通过 data_agent 入口跑。"""
import json
import re
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .ontology import COURSE, SOURCES, profile, run, structure


DB = COURSE.parent / "imaging-cloud/imaging.sqlite"


@unittest.skipUnless(DB.is_file() and (COURSE / "mapping.sql").is_file(), "需要修正版教学库和课程映射")
class OntologyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        queries = dict(re.findall(r"-- @(\w+)\n(.*?);", (COURSE / "mapping.sql").read_text(), re.S))
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            cls.tables = {k: [dict(r) for r in db.execute(sql)] for k, sql in queries.items()}
            cls.schema = {"tables": [], "foreign_keys": []}
            for name, in db.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
                info = list(db.execute("SELECT * FROM pragma_table_info(?)", (name,)))
                cls.schema["tables"].append(dict(name=name, primary_keys=[c["name"] for c in sorted(
                    info, key=lambda c: c["pk"]) if c["pk"]], columns=[
                    dict(name=c["name"], type=c["type"], nullable=not c["notnull"]) for c in info]))
        cls.sparse = {k: [] for k in SOURCES}
        cls.sparse["Hospital"] = cls.tables["Hospital"]

    def test_structure_before_rows_and_profiling(self):
        draft = structure(self.schema)
        self.assertEqual(len(draft["properties"]), 50)
        self.assertEqual(draft["properties"]["quantity"]["range"], "decimal")
        self.assertEqual(draft["properties"]["lineFen"]["range"], "integer")
        stats = profile(self.tables)
        self.assertEqual(stats["fields"]["Report.secondReviewTime"]["nulls"], 141)
        self.assertEqual(stats["same_bill_application_multi_line"], 61)
        self.assertEqual(stats["repeated_request_numbers"], 57)
        self.assertEqual(stats["line_amount_errors"], [])
        self.assertEqual(stats["bill_count_or_total_errors"], [])
        first, *rest = self.tables["FeeLine"]
        bad = profile({**self.tables, "FeeLine": [dict(first, lineFen=None), *rest]})
        self.assertEqual(bad["line_amount_errors"], [first["key"]])
        self.assertEqual(bad["bill_count_or_total_errors"], [first["billedOn_key"]])

    def test_pending_keeps_unseen_class(self):
        with TemporaryDirectory() as tmp:
            result = run(self.sparse, self.schema, output_dir=tmp)
            self.assertFalse(result["ready"])
            self.assertIn("Refund", result["diff"]["protected_classes"])
            self.assertIn("reversal", result["diff"]["protected_properties"])
            self.assertFalse((Path(tmp) / "demo-v1.0.ttl").exists())

    def test_missing_required_field_routes_to_review(self):
        invalid = {**self.sparse, "Hospital": [dict(h, hospitalName=None) for h in self.sparse["Hospital"]]}
        with TemporaryDirectory() as tmp:
            result = run(invalid, self.schema, approve_demo=True, output_dir=tmp)
            json.dumps(result)
            self.assertFalse(result["ready"])
            self.assertFalse(result["validation"]["conforms"])
            self.assertTrue((Path(tmp) / "quarantine.ttl").is_file())
            self.assertFalse((Path(tmp) / "validated.ttl").exists())
            self.assertIn("Refund", result["release"]["classes"])
